"""Module 3 - Sorting (floor-1 loose goods -> sorting belts of the 4 floors), run on its own.

The process is NOT re-implemented here: controller.py of the factory model is loaded as a library and its own code runs
unchanged (same coordinates, carton routes, belts, spirals, operator cycle):
  loose_worker / operator_cycle   operator picks a carton from a loose pallet and puts it on the carton belt (*U758)
  LoosePool                       both operators share the pallets standing on the spots
  LG.route + follow_path          carton belt -> incline -> spirals -> floor sorting loop -> sorting branch head
Only the hand-over points to the neighbour modules are replaced:
  Module 1 (Docking)   -> loose pallets (< 10 cartons/SKU) put on the feed spots evenly over the shift
  Module 4 (U1 unpack) -> a carton reaching the head of its sorting branch leaves this module there
See QUY_TAC_SORTING.md.

  python3 run_sorting.py [--days N] [--set key=value ...]
"""
import argparse
import asyncio
import io
import json
import math
import sys
import time
from collections import defaultdict
from contextlib import redirect_stdout
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(HERE.parent))
from report_common import HOUR, stats  # noqa: E402

DEFAULT_CONFIG = HERE / 'sorting_config.json'


def load_config(path=DEFAULT_CONFIG, overrides=None):
    module = {k: v for k, v in json.loads(Path(path).read_text(encoding='utf-8')).items() if not k.startswith('_')}
    module.update(overrides or {})
    for key in ('days', 'cycle_duration_s', 'odd_pallets_per_shift'):
        if float(module[key]) <= 0:
            raise ValueError(f'{key} must be > 0')
    if not 1 <= int(module['spot_count']) <= 8:
        raise ValueError('spot_count must be 1..8 (CAD spots)')
    if not 1 <= int(module['operator_count']) <= 2:
        raise ValueError('operator_count must be 1..2 (CAD operator positions)')
    if float(module['step_dt']) < 0.25:
        raise ValueError('step_dt must be >= 0.25 (operator cycles are timed, not animated)')
    return module


def load_controller(p, view=False):
    """Import controller.py: headless fast run, or real-time run that drives the Gazebo scene (view)."""
    dur = str(float(p['days']) * float(p['cycle_duration_s']))
    if view:
        sys.argv = ['controller.py', '--continuous', '--duration', dur]
    else:
        sys.argv = ['controller.py', '--fast', '--no-gz', '--continuous', '--step-dt', str(float(p['step_dt'])), '--duration', dur]
    with redirect_stdout(io.StringIO()):
        import controller as K
    K.C.update({k: v for k, v in p.items() if k in K.C})
    K.C['cycle_duration_s'] = float(p['cycle_duration_s'])
    if view:
        K.C['speed_multiplier'] = float(p['view_speed_multiplier'])
    K.ODD_RETURN_RATIO = max(0.0, min(1.0, float(p['odd_return_ratio'])))
    K.ODD_RETURN_PER = max(1, int(p['odd_return_cartons_per_pallet']))
    K._WORKER_RNG.seed(int(p['seed']))
    K.print = lambda *a, **kw: None                 # controller prints one line per event
    K._write_event = lambda record: None             # keep events in memory (K.events), not in events.jsonl
    K.events = []                                    # controller keeps only the last 2,000 (deque); keep all
    return K


def pallet_sizes(K, p, days):
    """Cartons on every loose (< 10/SKU) pallet, day by day: fixed, or as in the truck plan of the factory model."""
    n = int(p['odd_pallets_per_shift'])
    if p.get('cartons_per_pallet'):
        return [[int(p['cartons_per_pallet'])] * n for _ in range(days)]
    import truck_plan as TP
    out = []
    for d in range(days):
        sizes = [pal['cartons'] for tr in TP.build_day_plan(K.C, d) for pal in tr['pallets'] if pal.get('odd_type') == 'lt10']
        sizes = sizes or [int(K.C.get('loose_cartons_per_pallet', 30))]
        out.append([sizes[k % len(sizes)] for k in range(n)])
    return out


class SortingModule:
    def __init__(self, p, view=False):
        self.p = p
        self.view = view
        self.K = load_controller(p, view)
        self.S = float(p['cycle_duration_s'])
        self.days = int(p['days'])
        self.period = self.days * self.S
        self.sizes = pallet_sizes(self.K, p, self.days)
        self.spots = [s for s in self.K._LOOSE_SPOT_ORDER if s < int(p['spot_count'])]
        self.pallets = []        # {'id', 'arrival_s', 'cartons', 'placed_s', 'spot', 'empty_s'}
        self.trips = []          # one per carton: belt -> branch head
        self.on_belt = {}        # carton name -> (pallet, t on belt, operator)
        self.samples = []        # (t, spots busy, pallets waiting for a spot, cartons in transit)
        self.waiting = 0
        self.in_transit = 0
        self.tasks = []

    # ---------------------------------------------------------------- hand-over hooks
    def install_hooks(self):
        K, mod = self.K, self
        LG = K.LG
        original_event = K.loose_event

        def loose_event(state, **extra):
            if state == 'CARTON_ON_BELT':
                mod.on_belt[extra['carton']] = (extra.get('pallet'), K.scheduler.time, extra.get('operator'))
            elif state == 'LOOSE_PALLET_EMPTY':
                rec = mod.pallets[extra['pallet']]
                rec['empty_s'] = K.scheduler.time
            original_event(state, **extra)

        async def carton_trip(name, dest, branch, returned=False):
            """Same route and belt motion as controller.carton_trip; ends at the head of the sorting branch (Module 4)."""
            b = branch % len(LG.BRANCHES)
            pallet, t_belt, op = mod.on_belt.pop(name, (None, K.scheduler.time, None))
            pts = LG.route(dest, K.poses[name][0], b)
            total = LG.length(pts)
            to_merge = math.dist(pts[0], pts[1])        # along the carton belt to the incline (where both operators' cartons merge)
            t0 = K.scheduler.time
            mod.in_transit += 1
            try:
                await K.follow_path(name, pts, K.C['carton_conveyor_speed'])
            finally:
                mod.in_transit -= 1
            t1 = K.scheduler.time
            mod.trips.append({'pallet': pallet, 'op': op, 'floor': dest, 'branch': b + 1, 'returned': bool(returned),
                              'belt_s': t_belt, 'arrive_s': t1, 'len_m': total,
                              'merge_s': t0 + (t1 - t0) * to_merge / total if total > 0 else t0})
            K.send({name: (0., 0., -5., 0.)}, transmit=mod.view)
            K.FREE_CARTONS.put_nowait(name)
            if returned:
                K.loose_stats['cartons_returned'] += 1
                K.ODD_RETURN_PENDING[dest] += 1
                K.loose_event('ODD_CARTON_SET_ASIDE', carton=name, floor=dest, branch=b)
            else:
                K.loose_stats['cartons_delivered'] += 1
                K.loose_stats['per_floor'][dest] = K.loose_stats['per_floor'].get(dest, 0) + 1
                K.loose_event('CARTON_AT_BRANCH_HEAD', carton=name, floor=dest, branch=b)

        K.loose_event = loose_event
        K.carton_trip = carton_trip

    def setup(self):
        K = self.K
        K.STOP_REQUESTED = False
        while not K.FREE_CARTONS.empty():
            K.FREE_CARTONS.get_nowait()
        hidden = {f'carton_{i}': (K.LOOSE_SPOTS[0][0], K.LOOSE_SPOTS[0][1], -5, 0) for i in range(K.LOOSE_CARTON_POOL)}
        hidden.update({f'loose_pallet_{s}': (sp[0], sp[1], -5, sp[2]) for s, sp in enumerate(K.LOOSE_SPOTS)})
        K.poses.update(hidden)
        K.last_tx_poses.update(hidden)
        for i in range(K.LOOSE_CARTON_POOL):
            K.FREE_CARTONS.put_nowait(f'carton_{i}')
        for i, op in enumerate(K.LG.OPERATORS):
            K.send(K.LG.operator_pose(i, *K.LG.station(op)), transmit=False)

    # ---------------------------------------------------------------- inputs
    async def pallet_arrivals(self):
        """Module 1 output: loose pallets reach the feed spots evenly; a pallet waits at the dock when all spots are full."""
        K, sc = self.K, self.K.SLOT_COORD
        n = int(self.p['odd_pallets_per_shift'])
        interval = self.S / n
        for day in range(self.days):
            for k in range(n):
                t_arr = day * self.S + k * interval
                await K.engine.until(t_arr)
                if K.STOP_REQUESTED:
                    return
                seq = len(self.pallets)
                cartons = self.sizes[day][k]
                rec = {'id': seq, 'arrival_s': t_arr, 'cartons': cartons}
                self.pallets.append(rec)
                self.waiting += 1
                async with sc._c():
                    while (s := next((i for i in self.spots if not sc.loose_busy[i]), None)) is None:
                        await sc._c().wait()
                        if K.STOP_REQUESTED:
                            return
                    sc.loose_busy[s] = True
                self.waiting -= 1
                await K.LOOSE_SPOT_FREE[s].acquire()     # released by LoosePool when the last carton is off
                spot = K.LOOSE_SPOTS[s]
                names = K._alloc_loose_cartons(cartons)
                stack = K.LG.stack_positions(spot, cartons, total_height=K.ODD_PALLET_HEIGHT_M)
                K.send({c: pos + (spot[2],) for c, pos in zip(names, stack)}, transmit=self.view)
                K.send({f'loose_pallet_{s}': spot[:2] + (0, 0)}, transmit=self.view)
                rec.update(placed_s=K.scheduler.time, spot=s + 1)
                K.loose_event('LOOSE_PALLET_ON_SPOT', pallet=seq, spot=s, odd_type='lt10', cartons=cartons)
                K.tracker.record_odd_pallet('lt10', cartons)
                await K.LOOSE_POOL.add(s, seq, seq, list(zip(names, stack)))

    async def sampler(self):
        K = self.K
        while not K.STOP_REQUESTED:
            busy = sum(1 for i in self.spots if K.SLOT_COORD.loose_busy[i])
            self.samples.append((K.scheduler.time, busy, self.waiting, self.in_transit))
            await K.engine.until(K.scheduler.time + 60.0)

    async def progress(self):
        K = self.K
        t0 = time.monotonic()
        step = HOUR if self.view else self.S
        t = step
        while t <= self.period + 1e-6:
            await K.engine.until(t)
            if K.STOP_REQUESTED:
                return
            label = f'giờ {t / HOUR:g}' if self.view else f'ngày {t / self.S:g}/{self.days}'
            print(f'  xong {label} sau {time.monotonic() - t0:.0f} giây máy', flush=True)
            t += step

    # ---------------------------------------------------------------- run
    async def run(self):
        K = self.K
        self.setup()
        self.install_hooks()
        if self.view:
            import view_common as VC
            VC.install_flush_filter(K)
            await VC.connect(K)
        ticker = asyncio.create_task(K.engine.run())
        procs = [self.pallet_arrivals(), self.sampler(), self.progress(),
                 *(K.loose_worker(k) for k in range(int(self.p['operator_count'])))]
        self.tasks = [asyncio.create_task(c) for c in procs]
        try:
            stopper = asyncio.create_task(K.engine.until(self.period))
            watch = {stopper, ticker, *self.tasks}
            while stopper in watch and ticker in watch:
                done, _ = await asyncio.wait(watch, return_when=asyncio.FIRST_COMPLETED)
                for t in done:
                    watch.discard(t)
                    if t is not stopper and not t.cancelled() and t.exception() is not None:
                        raise t.exception()
        finally:
            K.STOP_REQUESTED = True

            async def until_after_stop(when):
                raise asyncio.CancelledError()   # see run_kho.py: loops must not spin once the clock is stopped
            K.engine.until = until_after_stop
            K.SLOT_COORD.wake_all()
            K.engine.running = False
            K.engine.wake_waiters()
            pending = [t for t in [*self.tasks, *K.background_tasks, ticker] if not t.done()]
            for t in pending:
                t.cancel()
            if pending:
                await asyncio.wait(pending, timeout=2.0)
        K.tracker.finalize(min(K.scheduler.time, self.period), 'Kết thúc kỳ đánh giá Module 3')


# ---------------------------------------------------------------- KPI summary
def clipped(spans, a, b):
    return sum(max(0.0, min(hi, b) - max(lo, a)) for lo, hi in spans)


def summarize(m, wall_s):
    K, p, S, period = m.K, m.p, m.S, m.period
    LG = K.LG
    n_hours = int(math.ceil(period / HOUR))
    floors, n_br = LG.floors(), len(LG.BRANCHES)
    n_ops = int(p['operator_count'])
    pallets, trips = m.pallets, m.trips

    def in_p(t):
        return t is not None and t < period

    arrived = [t for t in trips if in_p(t['arrive_s'])]
    on_belt_t = [t for e in K.events if e['state'] == 'CARTON_ON_BELT' for t in [e['demo_time_s']]]
    plan_pallets = int(p['odd_pallets_per_shift'])
    plan_cartons = [sum(day) for day in m.sizes]

    # operators: busy spans of the factory tracker (one span per carton cycle)
    ops = []
    for k in range(n_ops):
        w = K.tracker.workers.get(f'op_{k}', {})
        spans = w.get('busy_spans') or []
        busy = clipped(spans, 0, period)
        ops.append({'id': f'OP-T1-{k + 1:02d}', 'thung': sum(1 for e in K.events if e['state'] == 'CARTON_ON_BELT'
                                                             and e.get('operator') == k and in_p(e['demo_time_s'])),
                    'ho_tro_cheo': w.get('shared_picks', 0), 'lam_viec': 100 * busy / period, 'ranh': 100 - 100 * busy / period,
                    'spans': spans})
    for o in ops:
        o['chu_ky_s'] = (o['lam_viec'] / 100 * period / o['thung']) if o['thung'] else None

    # carton belt: spacing where the cartons of both operators merge (start of the incline)
    merges = sorted(t['merge_s'] for t in trips)
    speeds = [t['len_m'] / (t['arrive_s'] - t['belt_s']) for t in trips if t['arrive_s'] > t['belt_s']]
    v_eff = sum(speeds) / len(speeds) if speeds else float(p['carton_conveyor_speed'])
    gaps = [(b - a) * v_eff for a, b in zip(merges, merges[1:])]
    pitch = float(p['carton_belt_pitch_m'])
    belt_cap_h = float(p['carton_conveyor_speed']) * HOUR / pitch

    def day_rows():
        rows = []
        for d in range(m.days):
            t0, t1 = d * S, (d + 1) * S
            w = lambda t: t is not None and t0 <= t < t1  # noqa: E731
            arr = [t for t in trips if w(t['arrive_s'])]
            rows.append({
                'ngay': d + 1,
                'pallet_den': sum(1 for x in pallets if w(x['arrival_s'])),
                'pallet_het': sum(1 for x in pallets if w(x.get('empty_s'))),
                'thung_ke_hoach': plan_cartons[d],
                'thung_len_bang': sum(1 for t in on_belt_t if w(t)),
                'thung_den_tang': len(arr),
                'theo_tang': {f: sum(1 for t in arr if t['floor'] == f) for f in floors},
                'hoan': sum(1 for t in arr if t['returned']),
                'pallet_ton_cuoi_ca': sum(1 for x in pallets if x['arrival_s'] < t1 and not (x.get('empty_s') is not None and x['empty_s'] < t1)),
                'chu_ky_pallet_phut': stats([(x['empty_s'] - x['placed_s']) / 60 for x in pallets if w(x.get('empty_s'))]),
                'op_lam_viec': [100 * clipped(o['spans'], t0, t1) / S for o in ops],
            })
        return rows

    def hour_rows():
        rows = []
        by_h = defaultdict(list)
        for s in m.samples:
            by_h[int(s[0] // HOUR)].append(s)
        for h in range(n_hours):
            t0, t1 = h * HOUR, (h + 1) * HOUR
            w = lambda t: t is not None and t0 <= t < t1  # noqa: E731
            sm = by_h.get(h, [])
            avg = lambda i: (sum(s[i] for s in sm) / len(sm)) if sm else 0.0  # noqa: E731
            arr = [t for t in trips if w(t['arrive_s'])]
            rows.append({'gio': h + 1, 'ngay': int(t0 // S) + 1, 'gio_trong_ca': int((t0 % S) // HOUR) + 1,
                         'pallet_den': sum(1 for x in pallets if w(x['arrival_s'])),
                         'pallet_het': sum(1 for x in pallets if w(x.get('empty_s'))),
                         'thung_len_bang': sum(1 for t in on_belt_t if w(t)),
                         'thung_den_tang': len(arr),
                         'theo_tang': {f: sum(1 for t in arr if t['floor'] == f) for f in floors},
                         'op_lam_viec': [100 * clipped(o['spans'], t0, t1) / HOUR for o in ops],
                         'vi_tri_ban_tb': avg(1), 'pallet_cho_tb': avg(2), 'thung_tren_bang_tb': avg(3)})
        return rows

    per_branch = []
    for f in floors:
        for b in range(1, n_br + 1):
            sel = [t for t in arrived if t['floor'] == f and t['branch'] == b]
            per_branch.append({'tang': f, 'nhanh': b, 'thung': len(sel), 'den_u1': sum(1 for t in sel if not t['returned']),
                               'hoan': sum(1 for t in sel if t['returned']),
                               'van_chuyen_s': stats([t['arrive_s'] - t['belt_s'] for t in sel])})
    per_floor = []
    for f in floors:
        sel = [t for t in arrived if t['floor'] == f]
        ret = sum(1 for t in sel if t['returned'])
        per_floor.append({'tang': f, 'thung': len(sel), 'den_u1': len(sel) - ret, 'hoan': ret,
                          'pallet_hoan': ret // int(p['odd_return_cartons_per_pallet']),
                          'van_chuyen_s': stats([t['arrive_s'] - t['belt_s'] for t in sel]),
                          'quang_duong_m': (sum(t['len_m'] for t in sel) / len(sel)) if sel else 0.0})

    busy = [s[1] for s in m.samples]
    out = {
        'thoi_diem_xuat': datetime.now().strftime('%Y-%m-%d %H:%M:%S'), 'wall_s': wall_s,
        'thong_so': p, 'ky_danh_gia_s': period, 'so_ngay': m.days,
        'ke_hoach_ca': {'pallet': plan_pallets, 'thung_tb': sum(plan_cartons) / len(plan_cartons)},
        'ke_hoach_thung_ky': sum(plan_cartons),
        'thiet_bi': {'vi_tri': len(m.spots), 'cong_nhan': n_ops, 'tang': len(floors), 'nhanh_moi_tang': n_br,
                     'vi_tri_cad': len(K.LOOSE_SPOTS), 'cong_nhan_cad': len(LG.OPERATORS)},
        'tong': {
            'pallet_den': sum(1 for x in pallets if in_p(x['arrival_s'])),
            'pallet_dat': sum(1 for x in pallets if in_p(x.get('placed_s'))),
            'pallet_het': sum(1 for x in pallets if in_p(x.get('empty_s'))),
            'thung_cua_pallet_den': sum(x['cartons'] for x in pallets if in_p(x['arrival_s'])),
            'thung_len_bang': sum(1 for t in on_belt_t if in_p(t)),
            'thung_den_tang': len(arrived),
            'thung_den_u1': sum(1 for t in arrived if not t['returned']),
            'thung_hoan': sum(1 for t in arrived if t['returned']),
        },
        'chu_ky_phut': {
            'pallet_cho_vi_tri': stats([(x['placed_s'] - x['arrival_s']) / 60 for x in pallets if x.get('placed_s') is not None]),
            'pallet_tren_vi_tri': stats([(x['empty_s'] - x['placed_s']) / 60 for x in pallets if x.get('empty_s') is not None]),
            'pallet_den_het': stats([(x['empty_s'] - x['arrival_s']) / 60 for x in pallets if x.get('empty_s') is not None]),
            'thung_cho_boc': stats([(t['belt_s'] - pallets[t['pallet']]['placed_s']) / 60 for t in trips
                                    if t['pallet'] is not None and pallets[t['pallet']].get('placed_s') is not None]),
        },
        'van_chuyen_s': stats([t['arrive_s'] - t['belt_s'] for t in trips]),
        'bang_tai': {'van_toc_hieu_dung': v_eff, 'buoc_m': pitch, 'nang_luc_gio': belt_cap_h,
                     'khoang_cach_min_m': min(gaps) if gaps else None,
                     'so_lan_duoi_buoc': sum(1 for g in gaps if g < pitch), 'so_cap': len(gaps)},
        'vi_tri': {'tb': (sum(busy) / len(busy)) if busy else 0.0, 'max': max(busy, default=0),
                   'pallet_cho_max': max((s[2] for s in m.samples), default=0),
                   'thung_tren_bang_max': max((s[3] for s in m.samples), default=0)},
        'cong_nhan': [{k: v for k, v in o.items() if k != 'spans'} for o in ops],
        'tb_cong_nhan': sum(o['lam_viec'] for o in ops) / len(ops),
        'theo_tang': per_floor, 'theo_nhanh': per_branch,
        'ngay': day_rows(), 'gio': hour_rows(), 'pallet': pallets,
    }
    return out


def run_module(m):
    """Run on a private event loop (see run_kho.run_module)."""
    loop = asyncio.new_event_loop()
    loop.set_exception_handler(lambda _loop, _ctx: None)
    try:
        loop.run_until_complete(m.run())
    finally:
        asyncio.set_event_loop(None)


def main():
    ap = argparse.ArgumentParser(description='Module 3 - Sorting')
    ap.add_argument('--config', default=str(DEFAULT_CONFIG))
    ap.add_argument('--days', type=int)
    ap.add_argument('--view', action='store_true', help='điều khiển cảnh 3D sorting.sdf đang mở trong Gazebo')
    ap.add_argument('--out', default=None)
    ap.add_argument('--no-report', action='store_true')
    ap.add_argument('--set', action='append', default=[], metavar='KHOA=GIA_TRI')
    ap.add_argument('--report-only', action='store_true', help='dựng lại báo cáo từ ket_qua_sorting_day_du.json, không chạy mô phỏng')
    args = ap.parse_args()
    args.out = args.out or str(ROOT / 'reports' / 'sorting' / ('xem-3d' if args.view else ''))
    if args.report_only:
        from report_sorting import export
        r = json.loads((Path(args.out) / 'ket_qua_sorting_day_du.json').read_text(encoding='utf-8'))
        print(f'Báo cáo Excel: {export(r, Path(args.out))}', flush=True)
        return
    overrides = {'days': args.days} if args.days else {}
    for item in args.set:
        key, _, raw = item.partition('=')
        try:
            overrides[key.strip()] = json.loads(raw)
        except json.JSONDecodeError:
            overrides[key.strip()] = raw
    if args.view and not args.days:
        overrides['days'] = int(load_config(args.config)['view_days'])
    p = load_config(args.config, overrides)
    m = SortingModule(p, view=args.view)
    print(f"Module Sorting: {p['days']} ngày x {p['cycle_duration_s'] / 3600:g} giờ"
          f"{' (xem 3D, tua x' + str(p['view_speed_multiplier']) + ')' if args.view else ''}. {p['odd_pallets_per_shift']} pallet lẻ/ca "
          f"(~{sum(m.sizes[0])} thùng), {p['operator_count']} công nhân, {len(m.spots)} vị trí cấp băng.", flush=True)
    import view_common as VC
    VC.stop_on_signals()
    t0 = time.perf_counter()
    try:
        run_module(m)
    except (KeyboardInterrupt, RuntimeError) as exc:
        if not VC.is_view_stop(exc, m.view):
            raise
        print('Dừng giữa chừng: báo cáo phần đã chạy.', flush=True)
        m.K.STOP_REQUESTED = True
        m.period = min(m.period, m.K.scheduler.time)
        m.K.tracker.finalize(m.period, 'Dừng giữa chừng')
    wall = time.perf_counter() - t0
    r = summarize(m, wall)
    tg = r['tong']
    print(f"Xong sau {wall:.0f} giây máy. Pallet bốc hết {tg['pallet_het']}/{tg['pallet_den']}, thùng đến tầng "
          f"{tg['thung_den_tang']}/{tg['thung_len_bang']} (đến U1 {tg['thung_den_u1']}, gom hoàn {tg['thung_hoan']}).", flush=True)
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    summary = {k: v for k, v in r.items() if k not in ('pallet', 'gio')}
    (out_dir / 'ket_qua_sorting.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2, default=str), encoding='utf-8')
    (out_dir / 'ket_qua_sorting_day_du.json').write_text(json.dumps(r, ensure_ascii=False, default=str), encoding='utf-8')
    if not args.no_report:
        from report_sorting import export
        print(f'Báo cáo Excel: {export(r, out_dir)}', flush=True)


if __name__ == '__main__':
    main()
    sys.stdout.flush()
    sys.stderr.flush()
    import os
    os._exit(0)   # skip finalising the dropped controller coroutines (see run_kho.py)
