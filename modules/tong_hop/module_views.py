"""The 4 standalone module reports, measured inside the one integrated run.

Every module runner (run_docking / run_kho / run_sorting / run_van_chuyen) turns the records of its own run into a
result dict with summarize(m, ...), and its report draws the overview sheet (Tong_Quan) from that dict. Here the same
records are taken from the integrated run of controller.main, so the integrated report can show the overview sheet of
every module report with the same layout, the same criteria and the same code:

  Recorder(K, ...)        installed before K.main(): hooks that note what the events alone do not carry (dock of each
                          pallet, crew start of each truck, belt length of each carton trip, return phases of Zone 05)
                          and a 60-second sampler (stock, buffer bays, queues) like the samplers of the module runners.
  build(rec, ...)         after the run: one shim object per module with the attributes its summarize() reads, then
                          that summarize() itself -> {'docking': r, 'kho': r, 'sorting': r, 'van_chuyen': r}.

The hand-overs are real here (no stubs): a module's input is the measured output of the module before it.
"""
import contextvars
import inspect
import math
import sys
from collections import defaultdict
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
MODULES = HERE.parent
for _p in ('docking', 'kho_tu_dong', 'sorting', 'van_chuyen'):
    if str(MODULES / _p) not in sys.path:
        sys.path.insert(0, str(MODULES / _p))

HOUR = 3600.0
_RETURN_JOB = contextvars.ContextVar('return_job', default=None)


def _default(fn, name):
    """Default value of a keyword of the controller's consume callbacks (receive_even / receive_odd bind job_id there)."""
    try:
        p = inspect.signature(fn).parameters.get(name)
        return None if p is None or p.default is inspect.Parameter.empty else p.default
    except (TypeError, ValueError):
        return None


class Recorder:
    def __init__(self, K, S, period):
        self.K, self.S, self.period = K, S, period
        self.dock_pallets = []           # one per pallet built at a dock
        self.truck_extra = defaultdict(dict)   # truck id -> crew_s, done_s
        self.dock_cur = {}               # dock index -> {'tid', 'k'}
        self.waiting = {'even': 0, 'odd': 0}   # dock pallets waiting for a buffer bay / feed spot
        self.trips = {}                  # carton name -> open belt trip
        self.trip_list = []
        self.in_transit = 0
        self.u1_wait = 0
        self.z05_wait = 0
        self.returns = []                # Zone 05 partial returns (phases)
        self.req_partial = {}            # outbound request -> partial (controller pops REQ_IS_PARTIAL at dispatch)
        self.samples = {'kho': [], 'sorting': [], 'van_chuyen': []}
        self._plans = []
        self._started = False
        self._install()

    # ---------------------------------------------------------------- truck plan (same as controller.truck_arrivals)
    def plan_pallet(self, tid, k):
        import truck_plan as TP
        while sum(len(p) for p in self._plans) <= tid:
            first = sum(len(p) for p in self._plans)
            self._plans.append(TP.build_day_plan(self.K.C, len(self._plans), first_truck_id=first))
        for plan in self._plans:
            for tr in plan:
                if tr['truck_id'] == tid:
                    pals = tr['pallets']
                    return pals[k] if k < len(pals) else None
        return None

    # ---------------------------------------------------------------- hooks
    def _install(self):
        K, rec = self.K, self
        LG = K.LG
        dock_idx = {d['id']: i for i, d in enumerate(K.dock_flow.docks)}
        original_loose = K.loose_event

        def loose_event(state, **kw):
            t = K.scheduler.time
            if state == 'TRUCK_ARRIVAL' and not rec._started:
                rec._started = True
                asyncio_loop = __import__('asyncio').get_running_loop()
                asyncio_loop.create_task(rec.sampler())
            elif state == 'TRUCK_DOCKED':
                rec.dock_cur[dock_idx.get(kw.get('dock'))] = {'tid': kw['truck'] - 1, 'k': 0}
            elif state == 'DOCK_PRIMARY_START':
                cur = rec.dock_cur.get(dock_idx.get(kw.get('dock')))
                if cur is not None:
                    rec.truck_extra[cur['tid']].setdefault('crew_s', t)
            elif state == 'CARTON_ON_BELT':
                tr = rec.trips.setdefault(kw.get('carton'), {})
                tr.update(pallet=kw.get('pallet'), op=kw.get('operator'), belt_s=t)
            elif state == 'CARTON_WAITING_UNPACK':
                tr = rec.trips.pop(kw.get('carton'), None)
                rec.u1_wait += 1
                if tr and 'start' in tr and 'belt_s' in tr:
                    rec.in_transit -= 1
                    total, to_merge = tr.pop('len_m_'), tr.pop('to_merge')
                    t0 = tr.pop('start')
                    tr.update(floor=kw.get('floor'), branch=int(kw.get('branch', 0)) + 1, arrive_s=t, len_m=total,
                              merge_s=t0 + (t - t0) * to_merge / total if total > 0 else t0)
                    rec.trip_list.append(tr)
            elif state == 'WORKER_OPEN_CARTON':
                rec.u1_wait -= 1
            original_loose(state, **kw)
        K.loose_event = loose_event

        original_event = K.event

        def event(job, state, **kw):
            if state == 'OUTBOUND_REQUEST_QUEUED':
                rec.req_partial[job] = bool(K.REQ_IS_PARTIAL.get(job))
            elif state == 'PALLET_EXIT_GATE':
                rec.z05_wait += 1
            elif state == 'UNPACK_SPOT':
                rec.z05_wait -= 1
            original_event(job, state, **kw)
        K.event = event

        original_trip = K.carton_trip

        async def carton_trip(name, dest, branch):
            b = branch % len(LG.BRANCHES)
            pts = LG.route(dest, K.poses[name][0], b)
            tr = rec.trips.setdefault(name, {})
            tr.update(start=K.scheduler.time, len_m_=LG.length(pts), to_merge=math.dist(pts[0], pts[1]))
            rec.in_transit += 1
            return await original_trip(name, dest, branch)
        K.carton_trip = carton_trip

        flow = K.dock_flow
        original_deliver = flow.prestage_and_deliver
        original_release = flow.release_truck_crew

        async def prestage_and_deliver(i, k, count, claim_slot_fn, desired_kind='odd', next_desired_kind='odd', next_count=None,
                                       on_unloaded=None):
            cur = rec.dock_cur.get(i)
            tid = cur['tid'] if cur else None
            pal = rec.plan_pallet(tid, cur['k']) if cur else None
            if cur:
                cur['k'] += 1
            odd_type = (pal or {}).get('odd_type')
            base_even = (pal or {}).get('kind', desired_kind) == 'even'
            day = K.tracker.trucks.get(tid, {}).get('day') if tid is not None else None
            p = {'pallet': len(rec.dock_pallets) + 1, 'truck': (tid + 1) if tid is not None else None, 'day': day,
                 'dock': flow.docks[i]['id'], 'kind': 'even' if desired_kind == 'even' else 'odd', 'odd_type': odd_type,
                 'loai': 'chan' if base_even else f'le_{odd_type}', 'cartons': count}

            async def claim(di, dock_id, kk, n):
                p['stacked_s'] = K.scheduler.time
                rec.waiting[p['kind']] += 1
                try:
                    res = await claim_slot_fn(di, dock_id, kk, n)
                finally:
                    rec.waiting[p['kind']] -= 1
                if res is None:
                    return None
                kind, target, hold, consume = res
                p.update(kind=kind, claim_s=K.scheduler.time, job=_default(consume, 'job_id'), odd_idx=_default(consume, 'odd_idx'),
                         spot=_default(consume, 's'))
                rec.dock_pallets.append(p)

                async def consume_and_note(ii, cartons):
                    p['delivered_s'] = K.scheduler.time
                    return await consume(ii, cartons)
                return kind, target, hold, consume_and_note
            return await original_deliver(i, k, count, claim, desired_kind=desired_kind, next_desired_kind=next_desired_kind,
                                          next_count=next_count, on_unloaded=on_unloaded)

        async def release_truck_crew(i):
            out = await original_release(i)
            cur = rec.dock_cur.get(i)
            if cur is not None:
                rec.truck_extra[cur['tid']]['done_s'] = K.scheduler.time
            return out
        flow.prestage_and_deliver = prestage_and_deliver
        flow.release_truck_crew = release_truck_crew

        # Zone 05 partial returns: the phases of controller._z05_return_partial_pallet (spot -> staging -> gate)
        original_return = K._z05_return_partial_pallet
        original_jack = K._z05_jack_transfer

        async def return_partial(floor, zone, spot_xy, spot_idx, pallet_model, deck, leftover_items, job, level, sid, lane, **kw):
            x = {'job': job, 'floor': floor, 'port': zone + 1, 'cartons': len(leftover_items), 'start_s': K.scheduler.time}
            rec.returns.append(x)
            token = _RETURN_JOB.set(x)
            try:
                return await original_return(floor, zone, spot_xy, spot_idx, pallet_model, deck, leftover_items, job, level, sid, lane, **kw)
            finally:
                _RETURN_JOB.reset(token)

        async def jack_transfer(*a, **kw):
            x = _RETURN_JOB.get()
            phase2 = kw.get('return_home') is False
            if x is not None and phase2:
                x.setdefault('gate_free_s', K.scheduler.time)
            out = await original_jack(*a, **kw)
            if x is not None:
                if phase2:
                    x['at_gate_s'] = x['handed_s'] = K.scheduler.time
                else:
                    x.setdefault('staged_s', K.scheduler.time)
            return out
        K._z05_return_partial_pallet = return_partial
        K._z05_jack_transfer = jack_transfer

    async def sampler(self):
        """Every 60 s, as the samplers of the module runners."""
        K = self.K
        while not K.STOP_REQUESTED and K.scheduler.time < self.period:
            t = K.scheduler.time
            self.samples['kho'].append((t, K.stored.qsize(), sum(K.SLOT_COORD.pickup_busy), self.waiting['even'], K.out_queue.qsize()))
            self.samples['sorting'].append((t, sum(1 for b in K.SLOT_COORD.loose_busy if b), self.waiting['odd'], self.in_transit))
            u2_q = sum(sum(fst['u2_queued'].values()) for fst in K.Z05_FLOOR_STATE.values())
            self.samples['van_chuyen'].append((t, self.u1_wait, self.z05_wait, sum(1 for v in K.Z05_SPOT_BUSY.values() if v), u2_q))
            await K.engine.until(t + 60.0)
            if K.scheduler.time <= t:     # clock stopped
                return


# -------------------------------------------------------------------------------------------- after the run
class _Gauge:
    """Integral per hour of the number of open intervals (as run_docking.Gauge), plus its maximum."""

    def __init__(self, spans, end):
        from run_docking import add_interval
        self.by_hour = defaultdict(float)
        pts = []
        for a, b in spans:
            b = end if b is None else min(b, end)
            if a is None or b <= a:
                continue
            add_interval(self.by_hour, a, b)
            pts += [(a, 1), (b, -1)]
        cur = mx = 0
        for _, dv in sorted(pts):
            cur += dv
            mx = max(mx, cur)
        self.max = mx


def _pairs(events, start, end, key):
    """Intervals start -> end of the same key, in order (an unmatched start stays open: None)."""
    open_, out = defaultdict(list), []
    for e in events:
        if e['state'] == start:
            open_[e.get(key)].append(e['demo_time_s'])
        elif e['state'] == end and open_[e.get(key)]:
            out.append((e.get(key), open_[e.get(key)].pop(0), e['demo_time_s']))
    for k, ts in open_.items():
        out += [(k, t, None) for t in ts]
    return out


def docking(rec, K, mods, days, wall):
    import docking_common
    import run_docking as RD
    dk, params = docking_common.load_config(MODULES / 'docking' / 'docking_config.json', mods['docking'])
    c = dict(dk, days=days)
    S = float(c['cycle_duration_s'])
    end = K.scheduler.time
    trucks = {}
    for tid, t in K.tracker.trucks.items():
        x = rec.truck_extra.get(tid, {})
        d = {'truck': tid + 1, 'day': t.get('day'), 'arrival_s': t['arrival_s'], 'pallets': t.get('pallets'), 'cartons': t.get('cartons')}
        for key, val in (('docked_s', t.get('docked_s')), ('dock', t.get('dock')), ('crew_s', x.get('crew_s')),
                         ('departed_s', t.get('released_s')), ('done_s', x.get('done_s'))):
            if val is not None:
                d[key] = val
        trucks[tid] = d
    pallets = [{k: v for k, v in p.items() if v is not None or k in ('odd_type',)} for p in rec.dock_pallets]
    ev = K.events
    docks = K.dock_flow.docks
    di = {d['id']: i for i, d in enumerate(docks)}
    primary = _pairs([e for e in ev if e['state'] in ('DOCK_PRIMARY_START', 'DOCK_PRIMARY_END')], 'DOCK_PRIMARY_START', 'DOCK_PRIMARY_END', 'dock')
    helper = _pairs([e for e in ev if e['state'] in ('DOCK_HELPER_JOIN', 'DOCK_HELPER_LEAVE')], 'DOCK_HELPER_JOIN', 'DOCK_HELPER_LEAVE', 'dock')
    tl = list(trucks.values())
    busy = [(t.get('dock'), t['docked_s'], t.get('done_s')) for t in tl if 'docked_s' in t]
    job_bay = _pairs([e for e in ev if e['state'] in ('PICKUP_BAY_LOADED', 'AGV_CARRY_TO_INBOUND')], 'PICKUP_BAY_LOADED', 'AGV_CARRY_TO_INBOUND', 'job')
    spot = _pairs([e for e in ev if e['state'] in ('LOOSE_PALLET_ON_SPOT', 'LOOSE_PALLET_EMPTY')], 'LOOSE_PALLET_ON_SPOT', 'LOOSE_PALLET_EMPTY', 'pallet')
    G = lambda spans: _Gauge(spans, end)  # noqa: E731
    m = SimpleNamespace(
        c=c, shift=S, days=days, flow=SimpleNamespace(pool_size=K.dock_flow.pool_size, docks=docks), n_docks=len(docks),
        trucks=trucks, pallets=pallets, engine=SimpleNamespace(time=end),
        waits=[{'dock': e.get('dock'), 'kind': e['state'], 'start': e['start_s'], 'end': e['end_s']} for e in ev
               if e['state'] in ('DOCK_SLOT_WAIT', 'DOCK_GATE_WAIT') and 'start_s' in e],
        helper_joins=[e['demo_time_s'] for e in ev if e['state'] == 'DOCK_HELPER_JOIN'],
        g_crew=G([(a, b) for _, a, b in primary + helper]), g_primary=G([(a, b) for _, a, b in primary]),
        g_helpers=G([(a, b) for _, a, b in helper]),
        g_trucks_at_dock=G([(t['docked_s'], t.get('departed_s')) for t in tl if 'docked_s' in t]),
        g_docks_busy=G([(a, b) for _, a, b in busy]), g_queue=G([(t['arrival_s'], t.get('docked_s')) for t in tl]),
        g_buf={'even': G([(a, b) for _, a, b in job_bay]), 'odd': G([(a, b) for _, a, b in spot])},
        g_dock=[G([(a, b) for d, a, b in busy if d == docks[i]['id']]) for i in range(len(docks))],
        g_dock_crew=[G([(a, b) for d, a, b in primary + helper if di.get(d) == i]) for i in range(len(docks))],
        buffers=SimpleNamespace(slots={'even': list(K.INBOUND_PICKUP_SLOTS), 'odd': list(K.LOOSE_SPOTS)}),
        gt10_to_warehouse=str(c.get('odd_gt10_destination', 'kho')).lower() == 'kho')
    params = dict(params)
    return RD.summarize(m, params, wall)


def kho(rec, K, mods, days, wall, plan_in):
    import run_kho as RK
    p = dict(mods['kho'], days=days, inbound_pallets_per_shift=plan_in)
    S = float(p['cycle_duration_s'])
    placed = {e['job']: e['demo_time_s'] for e in K.events if e['state'] == 'PICKUP_BAY_LOADED'}
    # arrival = pallet ready at the dock; the wait before placing is the wait for a free bay (the dock-side drag to
    # the bay is Module 1 work, so it is not counted as waiting here)
    inbound = []
    for x in rec.dock_pallets:
        if x['kind'] == 'even' and x.get('job') is not None:
            t_in = placed.get(x['job'])
            wait = x['claim_s'] - x['stacked_s']
            inbound.append({'id': x['job'], 'arrival_s': (t_in - wait) if t_in is not None else x['stacked_s'], 'placed_s': t_in,
                            'bay': (K.JOB_BAY_IDX.get(x['job'], -1) + 1) or None})
    requests = {e['job']: {'t': e['demo_time_s'], 'partial': rec.req_partial.get(e['job'], False)} for e in K.events
                if e['state'] == 'OUTBOUND_REQUEST_QUEUED'}
    returns = {}
    for e in K.events:
        if e['state'] == 'Z05_PALLET_PARTIAL_RETURN':
            returns[e['job']] = {'type': 'partial', 'start_s': e['demo_time_s'], 'cartons': e.get('remaining')}
    m = SimpleNamespace(K=K, p=p, S=S, period=days * S, days=days, inbound=inbound, requests=requests, returns=returns,
                        samples=rec.samples['kho'])
    return RK.summarize(m, wall)


def sorting(rec, K, mods, days, wall, plan_pallets):
    import run_sorting as RS
    n_ops = max(1, min(len(K.LG.OPERATORS), int(K.C.get('loose_operator_count') or len(K.LG.OPERATORS))))   # operator_count
    p = dict(mods['sorting'], days=days, odd_pallets_per_shift=plan_pallets, operator_count=n_ops, spot_count=len(K.LOOSE_SPOTS),
             cartons_per_pallet=None)
    S = float(p['cycle_duration_s'])
    ev = K.events
    on_spot = {e['pallet']: e for e in ev if e['state'] == 'LOOSE_PALLET_ON_SPOT'}
    empty = {e['pallet']: e['demo_time_s'] for e in ev if e['state'] == 'LOOSE_PALLET_EMPTY'}
    by_idx = {x['odd_idx']: x for x in rec.dock_pallets if x['kind'] == 'odd' and x.get('odd_idx') is not None}
    pallets = []
    for i in range(max(by_idx, default=-1) + 1):
        x = by_idx.get(i)
        if x is None:      # never built at a dock (cannot happen in truck mode); keep the list indexed by pallet number
            pallets.append({'id': i, 'arrival_s': math.inf, 'cartons': 0})
            continue
        r = {'id': i, 'arrival_s': x['stacked_s'], 'cartons': x['cartons']}
        if i in on_spot:   # as Module 2: the wait before placing is the wait for a free spot
            r.update(arrival_s=on_spot[i]['demo_time_s'] - (x['claim_s'] - x['stacked_s']), placed_s=on_spot[i]['demo_time_s'],
                     spot=int(on_spot[i].get('spot', 0)) + 1)
        if i in empty:
            r['empty_s'] = empty[i]
        pallets.append(r)
    # CARTON_ON_BELT carries the job of the pallet (controller.LOOSE_POOL), the pallet list is numbered by odd pallet
    idx_of_job = {x['job']: x['odd_idx'] for x in by_idx.values() if x.get('job') is not None}
    trips = [dict(t, pallet=idx_of_job.get(t.get('pallet'))) for t in rec.trip_list]
    m = SimpleNamespace(K=K, p=p, S=S, period=days * S, days=days, sizes=RS.pallet_sizes(K, p, days),
                        spots=list(range(len(K.LOOSE_SPOTS))), pallets=pallets,
                        trips=[t for t in trips if t['pallet'] is not None],
                        samples=rec.samples['sorting'])
    out = RS.summarize(m, wall)
    out['pallet'] = [x for x in out['pallet'] if math.isfinite(x['arrival_s'])]
    return out


def van_chuyen(rec, K, mods, days, wall, loose_per_shift):
    import run_van_chuyen as RV
    kh = mods['kho']
    p = dict(mods['van_chuyen'], days=days, loose_cartons_per_shift=loose_per_shift, outbound_full_per_shift=kh['outbound_full_per_shift'],
             partial_every=kh['partial_every'], z05_cartons_per_pallet=kh['z05_cartons_per_pallet'],
             z05_partial_unpack_cartons=kh['z05_partial_unpack_cartons'])
    S = float(p['cycle_duration_s'])
    u1, open_u1 = [], {}
    requests, cur, trips_of, req_of = {}, {}, defaultdict(int), {}
    p1_done = defaultdict(int)
    for e in K.events:
        st, t = e['state'], e['demo_time_s']
        if st == 'CARTON_WAITING_UNPACK':
            open_u1[e.get('carton')] = len(u1)
            u1.append({'t': t, 'floor': e.get('floor'), 'branch': int(e.get('branch', 0)) + 1})
        elif st == 'WORKER_OPEN_CARTON' and e.get('carton') in open_u1:
            u1[open_u1[e['carton']]]['open_s'] = t
        elif st == 'CARTON_PLACED_ON_RACK' and e.get('carton') in open_u1:
            u1[open_u1.pop(e['carton'])]['done_s'] = t
        elif st == 'OUTBOUND_DISPATCH':
            req_of[e['job']] = e.get('request')
        elif st == 'PALLET_EXIT_GATE':
            job = e['job']
            trips_of[job] += 1
            key = job if trips_of[job] == 1 else (job, trips_of[job])   # a returned pallet can be dispatched again
            x = {'id': key, 't': t, 'gate_s': t, 'partial': rec.req_partial.get(req_of.get(job), False)}
            requests[key] = x
            cur[job] = x
        elif st == 'UNPACK_SPOT' and e['job'] in cur:
            x = cur.pop(e['job'])
            x.update(cleared_s=t, at_spot_s=t, spot_s=x['gate_s'], floor=e.get('floor'), spot=int(e.get('spot', 0)) + 1)
        elif st == 'P1_PACKED_CARTON_COMPLETED':
            p1_done[(e.get('floor'), e.get('p1_station'))] += 1
    returns = {}
    for k, x in enumerate(rec.returns):
        returns[x['job'] if x['job'] not in returns else (x['job'], k)] = {kk: v for kk, v in x.items() if kk != 'job'}
    m = SimpleNamespace(K=K, p=p, S=S, period=days * S, days=days, u1=u1, requests=requests, returns=returns,
                        samples=rec.samples['van_chuyen'], p1_done=p1_done)
    return RV.summarize(m, wall)


# per-item lists that the overview sheets do not use (kept out of ket_qua_tong_hop.json)
DROP = {'docking': ('gio', 'xe', 'pallet'), 'kho': ('gio', 'nhap', 'xuat'), 'sorting': ('gio',), 'van_chuyen': ('gio', 'lenh')}


def build(rec, K, mods, days, wall, plan):
    """plan: per-shift plan of the integrated run (summarize of run_tong_hop: 'ke_hoach')."""
    out = {}
    for name, fn in (('docking', lambda: docking(rec, K, mods, days, wall)),
                     ('kho', lambda: kho(rec, K, mods, days, wall, plan['pallet_kho'])),
                     ('sorting', lambda: sorting(rec, K, mods, days, wall, plan['pallet_sorting'])),
                     ('van_chuyen', lambda: van_chuyen(rec, K, mods, days, wall, plan['thung_le']))):
        try:
            r = fn()
            out[name] = {k: v for k, v in r.items() if k not in DROP[name]}
            out[name]['tich_hop'] = True
        except Exception as exc:  # noqa: BLE001  - one module sheet must not cost the whole report
            import traceback
            traceback.print_exc()
            out[name] = {'_loi_dung': f'{type(exc).__name__}: {exc}'}
    return out
