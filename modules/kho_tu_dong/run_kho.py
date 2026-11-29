"""Module 2 - Kho tự động (automated warehouse), run on its own.

The warehouse processes are NOT re-implemented here: controller.py of the factory model is loaded as a library and
its own coroutines run unchanged (same coordinates, routes, interlocks, battery rules):
  agv_worker            manual forklift: inbound buffer bay -> infeed chain -> input lift
  _run_inbound_job      input lift -> level buffer -> shuttle -> rack slot
  outbound_worker       shuttle -> output buffer -> output lift -> floor 1..4 -> outfeed gate
  _z05_return_partial_pallet  gate -> output lift -> shuttle -> rack slot (partial and odd-goods returns)
Only the hand-over points to the neighbour modules are replaced:
  Module 1 (Docking)   -> pallets put into the inbound buffer bays evenly over the shift
  Module 4 (Zone 05)   -> fixed times for pulling a pallet off the gate, unpacking part of it and pushing returns back
See QUY_TAC_KHO.md.

  python3 run_kho.py [--days N] [--set key=value ...]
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

DEFAULT_CONFIG = HERE / 'kho_config.json'
INITIAL_JOB_BASE = 10_000_000   # job ids of the initial stock (never collide with inbound ids)


def load_config(path=DEFAULT_CONFIG, overrides=None):
    module = {k: v for k, v in json.loads(Path(path).read_text(encoding='utf-8')).items() if not k.startswith('_')}
    module.update(overrides or {})
    for key in ('days', 'cycle_duration_s', 'inbound_pallets_per_shift', 'outbound_full_per_shift'):
        if float(module[key]) <= 0:
            raise ValueError(f'{key} must be > 0')
    return module


def requests_per_shift(p):
    """Full requests plus the partial ones: 1 of every `partial_every` requests is partial."""
    full, every = int(p['outbound_full_per_shift']), int(p['partial_every'])
    return int(round(full * every / (every - 1))) if every > 1 else full


def load_controller(p, view=False):
    """Import controller.py: headless fast run, or real-time run that drives the Gazebo scene (view)."""
    dur = str(float(p['days']) * float(p['cycle_duration_s']))
    if view:
        sys.argv = ['controller.py', '--continuous', '--duration', dur]
    else:
        sys.argv = ['controller.py', '--fast', '--no-gz', '--continuous', '--step-dt', str(float(p['step_dt'])), '--duration', dur]
    with redirect_stdout(io.StringIO()):
        import controller as K
    runtime = {k: v for k, v in p.items() if k in K.C}
    K.C.update(runtime)
    K.C['cycle_duration_s'] = float(p['cycle_duration_s'])
    if view:
        K.C['speed_multiplier'] = float(p['view_speed_multiplier'])
    K.SHUTTLE_CONT_S = float(p['shuttle_continuous_hours']) * 3600.0
    K.SHUTTLE_CHARGE_S = float(p['shuttle_charge_hours']) * 3600.0
    K.Z05_PARTIAL_CARTONS = int(p['z05_partial_unpack_cartons'])
    K.Z05_PARTIAL_EVERY = int(p['partial_every'])
    K.print = lambda *a, **kw: None                 # controller prints one line per event
    K._write_event = lambda record: None             # keep events in memory (K.events), not in events.jsonl
    K.events = []                                    # controller keeps only the last 2,000 (deque); keep all
    return K


class WarehouseModule:
    def __init__(self, p, view=False):
        self.p = p
        self.view = view
        self.K = load_controller(p, view)
        self.S = float(p['cycle_duration_s'])
        self.days = int(p['days'])
        self.period = self.days * self.S
        self.inbound = []        # {'id', 'arrival_s', 'placed_s', 'bay'}
        self.requests = {}       # request id -> {'t', 'partial'}
        self.returns = {}        # job -> {'type', 'start_s'}
        self.samples = []        # (t, stock, bays_busy, inbound_waiting, out_queue)
        self.inbound_waiting = 0
        self.tasks = []
        self._pallet_seq = 0
        self._odd_seq = 0

    # ---------------------------------------------------------------- helpers
    def take_pallet_model(self):
        """A pallet model name for a new pallet (pool of the factory model, extended when exhausted)."""
        K = self.K
        if not K.FREE_EVEN_PALLETS.empty():
            return K.FREE_EVEN_PALLETS.get_nowait()
        self._pallet_seq += 1
        name = f'pallet_m2_{self._pallet_seq}'
        K.poses[name] = (0.0, -17.0, -5.0, 0.0)
        K.last_tx_poses[name] = K.poses[name]
        return name

    def spawn(self, coro):
        t = asyncio.get_running_loop().create_task(coro)
        self.K.background_tasks.append(t)
        return t

    # ---------------------------------------------------------------- set-up (mirrors controller.main)
    def setup(self):
        K, p = self.K, self.p
        K.STOP_REQUESTED = False
        K._SHUTTLE_LEVEL_ACTIVE.update({lvl: f'shuttle_{lvl}' for lvl in range(9)})
        K._SHUTTLE_STANDBY = 'shuttle_9'
        K._SHUTTLE_LEVEL_OF.update({**{f'shuttle_{i}': i for i in range(9)}, 'shuttle_9': 0})
        K._SHUTTLE_DUTY_START.update({f'shuttle_{i}': 0.0 for i in range(9)})
        K._SHUTTLE_DUTY_START['shuttle_9'] = None
        K._SHUTTLE_CHARGE_UNTIL.clear()
        K.poses['shuttle_lift_cabin'] = (K.SHUTTLE_LIFT_XY[0], K.SHUTTLE_LIFT_XY[1], K.C['storage_levels'][0])
        K.OUT_MAIN_INFLIGHT[0] = K.OUT_MAIN_INFLIGHT[1] = 0
        K.send({k: v for i in range(K.N_FORKLIFTS) for k, v in K.assembly(i, K.PARKS[i], .02).items()}, transmit=False)
        for i in range(10):
            K.poses[f'shuttle_{i}'] = K.LAYOUT.slot_point(K.LAYOUT.parking[i // 9]) + (K.C['storage_levels'][i % 9],)
        for i in range(2):
            for direction in ('in', 'out'):
                K.poses[f'{direction}_lift_{i}'] = tuple(K.LAYOUT.data['ports'][direction][i]['lift']) + (.3,)
        while not K.FREE_EVEN_PALLETS.empty():
            K.FREE_EVEN_PALLETS.get_nowait()
        pool = [f'pallet_{j}' for j in range(K.C['jobs'])] + [f'pallet_pool_{i}' for i in range(int(K.C.get('continuous_extra_pallets', 0)))]
        for name in pool:
            K.poses[name] = (0.0, -17.0, -5.0, 0.0)
            K.last_tx_poses[name] = K.poses[name]
            K.FREE_EVEN_PALLETS.put_nowait(name)
        for r_idx in range(8):
            K.poses[f'z05_ret_deck_{r_idx}'] = (0.0, 0.0, -5.0, 0.0)
            K.FREE_RET_DECKS.put_nowait(f'z05_ret_deck_{r_idx}')
        # The 3D scene holds view_z05_cartons carton models per floor; the pool grows with unseen names if exhausted.
        n_z05 = min(K.Z05_CARTON_POOL, int(p.get('view_z05_cartons', 60))) if self.view else K.Z05_CARTON_POOL
        for f in K.LG.floors():
            for c_idx in range(n_z05):
                name = f'z05_carton_{f}_{c_idx}'
                K.poses[name] = (0.0, 0.0, -5.0, 0.0)
                K.FREE_Z05_CARTONS[f].put_nowait(name)
        for i in range(int(p['initial_stock_pallets'])):
            sid, level = K.initial_stock_cell(i)
            # Not prefixed 'pallet_': controller.floor_pallet_names() would add every racked pallet to the forklift
            # floor-obstacle scan on each step (racked pallets are skipped there anyway, but only after the scan).
            name = f'kho_stock_{i}'
            K.poses[name] = K.LAYOUT.slot_point(sid) + (K.C['storage_levels'][level], 0)
            K.stored.put_nowait((INITIAL_JOB_BASE + i, level, sid, i % 2, name))

    # ---------------------------------------------------------------- hand-over to Module 4 (Zone 05)
    def install_stubs(self):
        K, p, mod = self.K, self.p, self
        next_floor = {0: 0, 1: 0}

        async def claim_spot(worker):
            """Downstream has unlimited unpack spots: pick the next floor whose gate is free (round robin)."""
            floors = K.LG.floors()
            start = next_floor[worker]
            chosen = floors[start % len(floors)]
            for df in range(len(floors)):
                f = floors[(start + df) % len(floors)]
                if not (K.out_corner_locks[(worker, f - 1)].locked() or K.out_gate_locks[(worker, f - 1)].locked()):
                    chosen = f
                    break
            next_floor[worker] = (floors.index(chosen) + 1) % len(floors)
            return chosen, 0

        async def release_spot(floor, zone, spot_idx):
            return None

        async def pull_from_gate(floor, preferred_worker, gate_xy, spot_xy, pallet_model, job, on_gate_cleared=None):
            await K.engine.until(K.scheduler.time + float(p['gate_clear_s']))
            if on_gate_cleared is not None:
                on_gate_cleared()
            K.event(job, 'M2_GATE_CLEARED', floor=floor, zone=preferred_worker)

        async def unpack(floor, zone, spot_xy, pallet_model, job, spot_idx=None, level=0, sid='', lane=0, is_partial_override=None):
            per = int(p['z05_cartons_per_pallet'])
            on_pallet = K.PALLET_CARTONS.pop(pallet_model, per)
            take = int(p['z05_partial_unpack_cartons'])
            if is_partial_override and sid and on_pallet > take:
                await K.engine.until(K.scheduler.time + float(p['partial_return_after_s']))
                left = on_pallet - take
                items = list(zip(K._alloc_z05_cartons(floor, left), K.LG.z05_stack_positions(spot_xy, floor, left)))
                mod.returns[job] = {'type': 'partial', 'start_s': K.scheduler.time, 'cartons': left}
                await K._z05_return_partial_pallet(floor, zone, spot_xy, None, pallet_model, pallet_model, items, job, level, sid, lane)
                return
            K.send({pallet_model: (spot_xy[0], spot_xy[1], -5, 0)}, transmit=mod.view)
            K.FREE_EVEN_PALLETS.put_nowait(pallet_model)      # the pallet has left the warehouse system
            K.event(job, 'COMPLETE')
            K.completed += 1

        async def jack_transfer(floor, w_idx, from_xy, to_xy, load_poses_fn=None, z_load_start=None, z_load_end=None,
                                return_home=True, on_cleared_from=None):
            # Phase 1 of a return (spot -> staging, no warehouse lock held) has return_home=True,
            # phase 2 (staging -> gate, holding output port / corner / gate) has return_home=False.
            dur = float(p['return_stage_s'] if return_home else p['return_push_s'])
            await K.engine.until(K.scheduler.time + dur)
            if on_cleared_from is not None:
                on_cleared_from()
            if load_poses_fn is not None:
                z = K.LG.LEVELS[floor - 1] if z_load_end is None else z_load_end
                K.send(load_poses_fn(to_xy[0], to_xy[1], z), transmit=mod.view)

        async def busy_worker(wid, worker_key, coro, wait_intervals=None):
            return await coro

        async def jack_home(floor, w_idx, cur_y=None):
            return None

        K._claim_z05_spot = claim_spot
        K._release_z05_spot = release_spot
        K._z05_pull_from_gate = pull_from_gate
        K.z05_unpack_pallet = unpack
        K._z05_jack_transfer = jack_transfer
        K._run_busy_worker = busy_worker
        K._z05_return_jack_home = jack_home

    # ---------------------------------------------------------------- inputs
    async def inbound_arrivals(self):
        """Module 1 output: pallets reach the inbound buffer evenly; a pallet waits at the dock when all bays are full."""
        K = self.K
        n = int(self.p['inbound_pallets_per_shift'])
        interval = self.S / n
        seq = 0
        for day in range(self.days):
            for k in range(n):
                t_arr = day * self.S + k * interval
                await K.engine.until(t_arr)
                if K.STOP_REQUESTED:
                    return
                rec = {'id': seq, 'arrival_s': t_arr}
                self.inbound.append(rec)
                self.inbound_waiting += 1
                sc = K.SLOT_COORD
                async with sc._c():
                    while (bay := sc._free_bay()) is None:
                        await sc._c().wait()
                        if K.STOP_REQUESTED:
                            return
                    sc.pickup_busy[bay] = True
                self.inbound_waiting -= 1
                pallet = self.take_pallet_model()
                K.JOB_PALLET_MODEL[seq] = pallet
                K.JOB_BAY_IDX[seq] = bay
                K.JOB_EVEN_SEQ[seq] = seq
                K.send({pallet: K.INBOUND_PICKUP_SLOTS[bay]}, transmit=self.view)
                rec.update(placed_s=K.scheduler.time, bay=bay + 1)
                K.event(seq, 'INBOUND_ARRIVAL')
                K.event(seq, 'PICKUP_BAY_LOADED', bay=bay + 1)
                K.JOB_IN_QUEUE_T[seq] = K.scheduler.time
                await K.in_queue.put(seq)
                seq += 1

    async def outbound_requests(self):
        """Outbound orders evenly over the shift; 1 of every `partial_every` is a partial (Zone 05 returns the rest)."""
        K = self.K
        n = requests_per_shift(self.p)
        every = int(self.p['partial_every'])
        interval = self.S / n
        r = 0
        for day in range(self.days):
            for k in range(n):
                t_req = day * self.S + k * interval
                await K.engine.until(t_req)
                if K.STOP_REQUESTED:
                    return
                partial = every > 1 and r % every == 2 % every
                K.REQ_IS_PARTIAL[r] = partial
                K.REQ_QUEUE_T[r] = K.scheduler.time
                self.requests[r] = {'t': t_req, 'partial': partial}   # scheduled time (the clock may wake 1e-6 s early)
                K.event(r, 'OUTBOUND_REQUEST_QUEUED')
                await K.out_queue.put(r)
                r += 1

    async def odd_returns(self):
        """Pallets of left-over odd cartons coming back from the floors, evenly over the shift."""
        K = self.K
        n = int(self.p['odd_return_pallets_per_shift'])
        if n <= 0:
            return
        per = int(self.p['odd_return_cartons_per_pallet'])
        interval = self.S / n
        floors = K.LG.floors()
        for day in range(self.days):
            for k in range(n):
                t_ret = day * self.S + (k + .5) * interval
                await K.engine.until(t_ret)
                if K.STOP_REQUESTED:
                    return
                self._odd_seq += 1
                q = self._odd_seq
                floor, zone = floors[q % len(floors)], q % len(K.UNPACK_SPOTS)
                spot = K.UNPACK_SPOTS[zone][0]
                pallet = self.take_pallet_model()
                items = list(zip(K._alloc_z05_cartons(floor, per), K.LG.z05_stack_positions(spot, floor, per)))
                job = K.ODD_RETURN_JOB_BASE + q
                level, sid = q % len(K.C['storage_levels']), K.LAYOUT.job_slots[q % len(K.LAYOUT.job_slots)]
                K.send({pallet: (spot[0], spot[1], K.LG.LEVELS[floor - 1], 0.)}, transmit=self.view)
                self.returns[job] = {'type': 'odd', 'start_s': t_ret, 'cartons': per}
                self.spawn(K._z05_return_partial_pallet(floor, zone, spot, None, pallet, pallet, items, job, level, sid, zone,
                                                        ret_label='Hoàn kho (Hàng lẻ dư)'))

    async def sampler(self):
        K = self.K
        while not K.STOP_REQUESTED:
            self.samples.append((K.scheduler.time, K.stored.qsize(), sum(K.SLOT_COORD.pickup_busy),
                                 self.inbound_waiting, K.out_queue.qsize()))
            await K.engine.until(K.scheduler.time + 60.0)

    async def shift_end_recharge(self):
        """Same overnight rule as controller.main: all shuttles and forklifts start every shift fully charged."""
        K = self.K
        for d in range(1, self.days):
            await K.engine.until(d * self.S)
            if K.STOP_REQUESTED:
                return
            t = K.scheduler.time
            agv_untils = list(K._AGV_CHARGE_UNTIL.values())
            K._AGV_CHARGE_UNTIL.clear()
            K._AGV_CHARGE_HOURS.clear()
            for aid in list(K._AGV_DUTY_START):
                K._AGV_DUTY_START[aid] = t
            K._SHUTTLE_CHARGE_UNTIL.clear()
            for _, sid in K._SHUTTLE_LEVEL_ACTIVE.items():
                K._SHUTTLE_DUTY_START[sid] = t
            K.tracker.shift_end_recharge(t)
            if agv_untils:
                K.engine.release_waiters_at(agv_untils)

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
        self.install_stubs()
        if self.view:
            import view_common as VC
            VC.install_flush_filter(K)
            await VC.connect(K)
        ticker = asyncio.create_task(K.engine.run())
        procs = [self.inbound_arrivals(), self.outbound_requests(), self.odd_returns(), self.sampler(),
                 self.shift_end_recharge(), self.progress(),
                 *(K.agv_worker(i) for i in range(K.N_FORKLIFTS)), K.outbound_worker(0), K.outbound_worker(1)]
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
                # engine.until returns at once after a stop; loops such as controller.drive_async (waiting for a
                # traffic-compatible plan in `while True`) would then spin forever without yielding. Cancel instead.
                raise asyncio.CancelledError()
            K.engine.until = until_after_stop
            K.SLOT_COORD.wake_all()
            K.engine.running = False
            K.engine.wake_waiters()
            pending = [t for t in [*self.tasks, *K.background_tasks, ticker] if not t.done()]
            for t in pending:
                t.cancel()
            # Some controller coroutines catch the cancellation and wait on a condition that is never notified once
            # the simulation is stopped. The period is already over, so do not wait for them.
            if pending:
                await asyncio.wait(pending, timeout=2.0)
        K.tracker.finalize(min(K.scheduler.time, self.period), 'Kết thúc kỳ đánh giá Module 2')


# ---------------------------------------------------------------- KPI summary
def summarize(m, wall_s):
    K, p, S, period = m.K, m.p, m.S, m.period
    n_hours = int(math.ceil(period / HOUR))
    ev = defaultdict(list)
    for e in K.events:
        ev[e['state']].append(e)

    # inbound pallets: buffer bay -> stored
    stored_t = {e['job']: e['demo_time_s'] for e in ev['PALLET_STORED']}
    picked_t = {e['job']: e['demo_time_s'] for e in ev['AGV_CARRY_TO_INBOUND']}
    for rec in m.inbound:
        rec['picked_s'] = picked_t.get(rec['id'])
        rec['stored_s'] = stored_t.get(rec['id'])

    # outbound requests: request -> dispatch -> gate -> cleared
    current = {}
    for e in K.events:
        st = e['state']
        if st == 'OUTBOUND_DISPATCH':
            r = e.get('request')
            current[e['job']] = r
            if r in m.requests:
                m.requests[r]['dispatch_s'] = e['demo_time_s']
                m.requests[r]['job'] = e['job']
        elif st == 'PALLET_EXIT_GATE' and e['job'] in current:
            r = current[e['job']]
            if r in m.requests and 'gate_s' not in m.requests[r]:
                m.requests[r]['gate_s'] = e['demo_time_s']
        elif st == 'M2_GATE_CLEARED' and e['job'] in current:
            r = current.pop(e['job'])
            if r in m.requests:
                m.requests[r]['cleared_s'] = e['demo_time_s']
    returned_t = defaultdict(list)
    for e in ev['PALLET_RETURNED_TO_STORAGE']:
        returned_t[e['job']].append(e['demo_time_s'])
    for job, rec in m.returns.items():
        later = [t for t in returned_t.get(job, []) if t >= rec['start_s']]
        rec['stored_s'] = min(later) if later else None

    def in_p(t):
        return t is not None and t < period

    inbound = m.inbound
    reqs = list(m.requests.values())
    rets = list(m.returns.values())
    plan = {'nhap': int(p['inbound_pallets_per_shift']), 'xuat': requests_per_shift(p),
            'xuat_het': int(p['outbound_full_per_shift']), 'hoan_le': int(p['odd_return_pallets_per_shift'])}
    plan['xuat_tam'] = plan['xuat'] - plan['xuat_het']
    plan['hoan'] = plan['xuat_tam'] + plan['hoan_le']

    def day_rows():
        rows = []
        for d in range(m.days):
            t0, t1 = d * S, (d + 1) * S
            w = lambda t: t is not None and t0 <= t < t1  # noqa: E731
            rows.append({
                'ngay': d + 1,
                'nhap_den': sum(1 for r in inbound if w(r['arrival_s'])),
                'nhap_cat': sum(1 for r in inbound if w(r.get('stored_s'))),
                'xuat_lenh': sum(1 for r in reqs if w(r['t'])),
                'xuat_ra_cong': sum(1 for r in reqs if w(r.get('gate_s'))),
                'xuat_het': sum(1 for r in reqs if w(r.get('gate_s')) and not r['partial']),
                'xuat_tam': sum(1 for r in reqs if w(r.get('gate_s')) and r['partial']),
                'hoan_cat': sum(1 for r in rets if w(r.get('stored_s'))),
                'hoan_tam': sum(1 for r in rets if w(r.get('stored_s')) and r['type'] == 'partial'),
                'hoan_le': sum(1 for r in rets if w(r.get('stored_s')) and r['type'] == 'odd'),
                'ton_cuoi_ca': next((s[1] for s in reversed(m.samples) if s[0] < t1), None),
                'nhap_ton_cuoi_ca': sum(1 for r in inbound if r['arrival_s'] < t1 and not (r.get('stored_s') is not None and r['stored_s'] < t1)),
                'xuat_ton_cuoi_ca': sum(1 for r in reqs if r['t'] < t1 and not (r.get('gate_s') is not None and r['gate_s'] < t1)),
                'nhap_chu_ky_phut': stats([(r['stored_s'] - r['arrival_s']) / 60 for r in inbound if w(r.get('stored_s'))]),
                'xuat_chu_ky_phut': stats([(r['gate_s'] - r['t']) / 60 for r in reqs if w(r.get('gate_s'))]),
            })
        return rows

    def hour_rows():
        rows = []
        samples_by_h = defaultdict(list)
        for s in m.samples:
            samples_by_h[int(s[0] // HOUR)].append(s)
        for h in range(n_hours):
            t0, t1 = h * HOUR, (h + 1) * HOUR
            w = lambda t: t is not None and t0 <= t < t1  # noqa: E731
            sm = samples_by_h.get(h, [])
            avg = lambda i: (sum(s[i] for s in sm) / len(sm)) if sm else 0.0  # noqa: E731
            rows.append({'gio': h + 1, 'ngay': int(t0 // S) + 1, 'gio_trong_ca': int((t0 % S) // HOUR) + 1,
                         'nhap_den': sum(1 for r in inbound if w(r['arrival_s'])),
                         'nhap_cat': sum(1 for r in inbound if w(r.get('stored_s'))),
                         'xuat_lenh': sum(1 for r in reqs if w(r['t'])),
                         'xuat_ra_cong': sum(1 for r in reqs if w(r.get('gate_s'))),
                         'hoan_cat': sum(1 for r in rets if w(r.get('stored_s'))),
                         'ton_kho_tb': avg(1), 'o_buffer_tb': avg(2), 'pallet_cho_o_tb': avg(3), 'lenh_cho_tb': avg(4)})
        return rows

    def three_state(d):
        return {'lam_viec': d.get('active_pct', 0.0), 'cho': d.get('cmd_wait_pct', 0.0), 'ranh': d.get('pure_idle_pct', 0.0)}

    tr = K.tracker
    shuttles = []
    for sid in sorted(tr.shuttles, key=lambda s: int(str(s).split('_')[-1])):
        sh = tr.shuttles[sid]
        shuttles.append({'id': sid, 'tang': sh.get('level', None), 'nhap': sh.get('inbound_count', 0),
                         'xuat': sh.get('outbound_count', 0) + sh.get('partial_out_count', 0), 'hoan': sh.get('return_count', 0),
                         'quang_duong_m': sh.get('distance_m', 0.0), 'sac_gio': sh.get('charge_s', 0.0) / HOUR,
                         'trang_thai': sh.get('status', ''), **three_state(sh)})
    lifts = []
    for lid in sorted(tr.lifts):
        lf = tr.lifts[lid]
        lifts.append({'id': lid, 'loai': 'Thang nhập' if lid.startswith('in_') else 'Thang xuất',
                      'nhap': lf.get('inbound_count', 0), 'xuat': lf.get('outbound_count', 0) + lf.get('partial_out_count', 0),
                      'hoan': lf.get('return_count', 0), 'quang_duong_m': lf.get('distance_m', 0.0), **three_state(lf)})
    forklifts = []
    for aid in sorted(a for a in tr.agvs if str(a).startswith('agv_')):
        a = tr.agvs[aid]
        forklifts.append({'id': aid, 'chuyen': a.get('missions_completed', a.get('missions_started', 0)),
                          'quang_duong_m': a.get('total_distance_m', 0.0), 'lam_viec': a.get('active_pct', 0.0),
                          'cho': a.get('wait_pct', 0.0), 'ranh': a.get('pure_idle_pct', 0.0),
                          'sac_gio': a.get('charge_s', 0.0) / HOUR})

    def mean(rows, key):
        return sum(r[key] for r in rows) / len(rows) if rows else 0.0

    main_sh = [s for s in shuttles if s['id'] != 'shuttle_9']
    out = {
        'thoi_diem_xuat': datetime.now().strftime('%Y-%m-%d %H:%M:%S'), 'wall_s': wall_s,
        'thong_so': p, 'ke_hoach_ca': plan, 'ky_danh_gia_s': period, 'so_ngay': m.days,
        'thiet_bi': {'xe_nang': K.N_FORKLIFTS, 'shuttle': 10, 'thang_nhap': len(K.LAYOUT.data['ports']['in']),
                     'thang_xuat': len(K.LAYOUT.data['ports']['out']), 'o_buffer': len(K.INBOUND_PICKUP_SLOTS),
                     'tang_kho': len(K.C['storage_levels']), 'tang_xuat': len(K.C['output_levels']),
                     'o_ke_moi_tang': len(K.LAYOUT.slots)},
        'tong': {
            'nhap_den': sum(1 for r in inbound if in_p(r['arrival_s'])),
            'nhap_cat': sum(1 for r in inbound if in_p(r.get('stored_s'))),
            'xuat_lenh': sum(1 for r in reqs if in_p(r['t'])),
            'xuat_ra_cong': sum(1 for r in reqs if in_p(r.get('gate_s'))),
            'xuat_het': sum(1 for r in reqs if in_p(r.get('gate_s')) and not r['partial']),
            'xuat_tam': sum(1 for r in reqs if in_p(r.get('gate_s')) and r['partial']),
            'hoan_bat_dau': sum(1 for r in rets if in_p(r['start_s'])),
            'hoan_cat': sum(1 for r in rets if in_p(r.get('stored_s'))),
            'hoan_tam': sum(1 for r in rets if in_p(r.get('stored_s')) and r['type'] == 'partial'),
            'hoan_le': sum(1 for r in rets if in_p(r.get('stored_s')) and r['type'] == 'odd'),
        },
        'chu_ky_phut': {
            'nhap_cho_xe_nang': stats([(r['picked_s'] - r['placed_s']) / 60 for r in inbound if r.get('picked_s') and r.get('placed_s') is not None]),
            'nhap_buffer_den_cat': stats([(r['stored_s'] - r['placed_s']) / 60 for r in inbound if r.get('stored_s') and r.get('placed_s') is not None]),
            'nhap_cho_o_buffer': stats([(r['placed_s'] - r['arrival_s']) / 60 for r in inbound if r.get('placed_s') is not None]),
            'xuat_lenh_den_cong': stats([(r['gate_s'] - r['t']) / 60 for r in reqs if r.get('gate_s')]),
            'xuat_lenh_den_shuttle': stats([(r['dispatch_s'] - r['t']) / 60 for r in reqs if r.get('dispatch_s')]),
            'hoan_cong_den_cat': stats([(r['stored_s'] - r['start_s']) / 60 for r in rets if r.get('stored_s')]),
        },
        'ton_kho': {'dau': int(p['initial_stock_pallets']), 'cuoi': m.samples[-1][1] if m.samples else None,
                    'max': max((s[1] for s in m.samples), default=0), 'min': min((s[1] for s in m.samples), default=0)},
        'buffer': {'tb': (sum(s[2] for s in m.samples) / len(m.samples)) if m.samples else 0.0,
                   'max': max((s[2] for s in m.samples), default=0),
                   'pallet_cho_o_max': max((s[3] for s in m.samples), default=0),
                   'lenh_cho_max': max((s[4] for s in m.samples), default=0)},
        'shuttle': shuttles, 'thang': lifts, 'xe_nang': forklifts,
        'tb_shuttle_chinh': {k: mean(main_sh, k) for k in ('lam_viec', 'cho', 'ranh')},
        'tb_thang_nhap': {k: mean([x for x in lifts if x['loai'] == 'Thang nhập'], k) for k in ('lam_viec', 'cho', 'ranh')},
        'tb_thang_xuat': {k: mean([x for x in lifts if x['loai'] == 'Thang xuất'], k) for k in ('lam_viec', 'cho', 'ranh')},
        'tb_xe_nang': {k: mean(forklifts, k) for k in ('lam_viec', 'cho', 'ranh')},
        'loi': {'shuttle': sum(sh.get('fault_count', 0) for sh in tr.shuttles.values()),
                'thang': sum(lf.get('fault_count', 0) for lf in tr.lifts.values()),
                'xe_nang': sum(a.get('fault_count', 0) for aid, a in tr.agvs.items() if str(aid).startswith('agv_'))},
        'ngay': day_rows(), 'gio': hour_rows(),
        'nhap': inbound, 'xuat': [{'request': r, **v} for r, v in sorted(m.requests.items())],
        'hoan': [{'job': j, **v} for j, v in m.returns.items()],
    }
    return out


def run_module(m):
    """Run the module on a private event loop. asyncio.run() would wait at the end for every leftover controller
    task, and a few of them never finish once the simulation has stopped (see WarehouseModule.run)."""
    loop = asyncio.new_event_loop()
    loop.set_exception_handler(lambda _loop, _ctx: None)   # leftover tasks are dropped on purpose
    try:
        loop.run_until_complete(m.run())
    finally:
        asyncio.set_event_loop(None)


def main():
    ap = argparse.ArgumentParser(description='Module 2 - Kho tự động')
    ap.add_argument('--config', default=str(DEFAULT_CONFIG))
    ap.add_argument('--days', type=int)
    ap.add_argument('--view', action='store_true', help='điều khiển cảnh 3D kho_tu_dong.sdf đang mở trong Gazebo')
    ap.add_argument('--out', default=None)
    ap.add_argument('--no-report', action='store_true')
    ap.add_argument('--set', action='append', default=[], metavar='KHOA=GIA_TRI')
    ap.add_argument('--report-only', action='store_true', help='dựng lại báo cáo từ ket_qua_kho_day_du.json, không chạy mô phỏng')
    args = ap.parse_args()
    args.out = args.out or str(ROOT / 'reports' / 'kho_tu_dong' / ('xem-3d' if args.view else ''))
    if args.report_only:
        from report_kho import export
        r = json.loads((Path(args.out) / 'ket_qua_kho_day_du.json').read_text(encoding='utf-8'))
        print(f'Báo cáo Excel: {export(r, Path(args.out))}', flush=True)
        return
    overrides = {'days': args.days} if args.days else {}
    if args.view and not args.days:
        overrides['days'] = int(load_config(args.config)['view_days'])
    for item in args.set:
        key, _, raw = item.partition('=')
        try:
            overrides[key.strip()] = json.loads(raw)
        except json.JSONDecodeError:
            overrides[key.strip()] = raw
    p = load_config(args.config, overrides)
    m = WarehouseModule(p, view=args.view)
    print(f"Module Kho tự động: {p['days']} ngày x {p['cycle_duration_s'] / 3600:g} giờ"
          f"{' (xem 3D, tua x' + str(p['view_speed_multiplier']) + ')' if args.view else ''}. Nhập {p['inbound_pallets_per_shift']} pallet/ca, "
          f"xuất {requests_per_shift(p)} lệnh/ca ({p['outbound_full_per_shift']} bóc hết), hoàn hàng lẻ {p['odd_return_pallets_per_shift']}/ca, "
          f"tồn đầu {p['initial_stock_pallets']} pallet.", flush=True)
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
    print(f"Xong sau {wall:.0f} giây máy. Nhập {tg['nhap_cat']}/{tg['nhap_den']} pallet đã cất, xuất {tg['xuat_ra_cong']}/{tg['xuat_lenh']} lệnh ra cổng, "
          f"hoàn kho {tg['hoan_cat']}/{tg['hoan_bat_dau']} pallet.", flush=True)
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    summary = {k: v for k, v in r.items() if k not in ('nhap', 'xuat', 'hoan', 'gio')}
    (out_dir / 'ket_qua_kho.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2, default=str), encoding='utf-8')
    # Full result (incl. per-pallet rows) so the report can be rebuilt without re-running: --report-only
    (out_dir / 'ket_qua_kho_day_du.json').write_text(json.dumps(r, ensure_ascii=False, default=str), encoding='utf-8')
    (out_dir / 'events.jsonl').write_text('\n'.join(json.dumps(e, ensure_ascii=False, default=str) for e in m.K.events), encoding='utf-8')
    if not args.no_report:
        from report_kho import export
        print(f'Báo cáo Excel: {export(r, out_dir)}', flush=True)


if __name__ == '__main__':
    main()
    sys.stdout.flush()
    sys.stderr.flush()
    # Skip interpreter shutdown: it would finalise the dropped controller coroutines one by one and print a
    # "CancelledError ignored" trace for each. All results are already written.
    import os
    os._exit(0)
