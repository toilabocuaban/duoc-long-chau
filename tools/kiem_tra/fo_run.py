"""Run File 29 (run_tong_hop.py, fast) for 1 day; WITH_FO=1 also attaches the 3D-only finished-trolley flow.
Writes <out>/fo_check.json with the flow statistics, its events and checks."""
import json, math, os, sys
from pathlib import Path

ROOT = Path(sys.argv[1]).resolve()
OUT = Path(sys.argv[2]).resolve()
DAYS = sys.argv[3] if len(sys.argv) > 3 else '1'
sys.path[:0] = [str(ROOT / 'modules' / 'tong_hop'), str(ROOT / 'modules'), str(ROOT)]
os.chdir(ROOT)
import run_tong_hop as R

HOLD = {}
orig = R.load_controller


def load_controller(*a, **k):
    K = orig(*a, **k)
    HOLD['K'] = K
    if os.environ.get('WITH_FO') == '1':
        from finished_outbound import FinishedOutbound
        if os.environ.get('DBG') == 'trace':
            async def traced(self):
                k = self.k
                print('TRUCK start t=', k.scheduler.time, 'running', k.engine.running, 'waiters', len(k.engine._waiters), flush=True)
                await k.engine.until(28800.)
                print('TRUCK woke t=', k.scheduler.time, 'waiters', len(k.engine._waiters), flush=True)
                os._exit(3)
            FinishedOutbound.truck_pickups = traced
        if os.environ.get('DBG') == 'isolated':
            from contextlib import asynccontextmanager
            @asynccontextmanager
            async def free(self, lane, x, *legs):
                yield
            FinishedOutbound.forklift_crossing = free
            private = {f: K.AN.Traffic(K.AGV_TRAFFIC[f].net) for f in K.AGV_TRAFFIC}
            trip = K.agv_trip
            async def agv_trip(floor, agv, *a, **kw):
                if str(agv).startswith('finished_') and kw.get('traffic') is None:
                    kw['traffic'] = private[floor]
                return await trip(floor, agv, *a, **kw)
            K.agv_trip = agv_trip
        if os.environ.get('DBG') == 'stress':
            import asyncio
            start0 = FinishedOutbound.start
            def start(self):
                tasks = start0(self)
                async def inject():
                    k = self.k; n = 0; gap = 28800. / 250
                    while n < 250 and not k.STOP_REQUESTED:
                        await k.engine.until(300. + n * gap)
                        self.jobs.put_nowait((1 + n % 4, (n * 5) % len(k.LG.P1_STATIONS))); n += 1
                        self.stats['injected'] = n
                        self.stats['max_queue'] = max(self.stats.get('max_queue', 0), self.jobs.qsize())
                tasks.append(asyncio.create_task(inject()))
                return tasks
            FinishedOutbound.start = start
        K.FINISHED_OUTBOUND = FinishedOutbound(K)
    return K


R.load_controller = load_controller
sys.argv = ['run_tong_hop.py', '--days', DAYS, '--out', str(OUT)]
for item in filter(None, os.environ.get('SETS', '').split()):
    sys.argv += ['--set', item]
R.main()

K = HOLD['K']
res = json.loads((OUT / 'ket_qua_tong_hop.json').read_text(encoding='utf-8'))
check = {'trolley_cap': K.TROLLEY_CAP, 'p1_carton_models': K.P1_CARTON_MODELS,
         'sim_end_s': K.scheduler.time, 'agv_traffic': dict(K.agv_traffic_stats)}
packed = [e for e in K.events if e.get('state') == 'P1_PACKED_CARTON_COMPLETED']
check['p1_packed_events'] = len(packed)
check['p1_trolley_swap_tasks'] = sum(1 for t in K.tracker.agv_tasks if str(t['task_code']).startswith('PK-P1T-'))
fo = getattr(K, 'FINISHED_OUTBOUND', None)
if fo is not None:
    import finished_outbound as F
    ev = [e for e in K.events if str(e.get('state', '')).startswith('FINISHED_')]
    check['fo_stats'] = fo.stats
    check['fo_events'] = {}
    for e in ev:
        check['fo_events'][e['state']] = check['fo_events'].get(e['state'], 0) + 1
    # per-desk count: every full trolley = capacity packed cartons of one desk
    per_desk = {}
    for e in packed:
        key = (e['floor'], e['p1_station'])
        per_desk[key] = per_desk.get(key, 0) + 1
    expected_full = sum(n // fo.capacity for n in per_desk.values())
    check['expected_full_trolleys'] = expected_full
    check['jobs_left'] = fo.jobs.qsize()
    # staged trolleys sit on their staging slot; drops happened at the dock drop point
    bad = []
    for did, slots in fo.occupied.items():
        dock = next(d for d in F.DOCKS if d['id'] == did)
        for slot, name in slots.items():
            if name is None:
                continue
            p = K.poses.get(name)
            if p is None or math.dist(p[:2], dock['staging'][slot]) > 1e-6 or abs(p[2]) > 1e-6:
                bad.append((name, p))
    check['staged_bad'] = bad
    check['staged_now'] = sum(1 for s in fo.occupied.values() for n in s.values() if n)
    drops = [e for e in ev if e['state'] == 'FINISHED_AGV_DROPPED']
    check['drop_docks'] = sorted({e['dock'] for e in drops})
    check['first_events'] = ev[:12]
    disp = {}; cyc = []
    for e in ev:
        key = (e.get('floor'), e.get('p1_station'), e.get('lift'))
        if e['state'] == 'FINISHED_AGV_DISPATCHED': disp.setdefault(key, []).append(e['demo_time_s'])
        if e['state'] == 'FINISHED_AGV_DROPPED' and disp.get(key): cyc.append(e['demo_time_s'] - disp[key].pop(0))
    check['dispatch_to_drop_s'] = {'n': len(cyc), 'avg': sum(cyc) / len(cyc) if cyc else None, 'max': max(cyc) if cyc else None}
    dt = sorted(e['demo_time_s'] for e in ev if e['state'] == 'FINISHED_AGV_DISPATCHED')
    gaps = [b - a for a, b in zip(dt, dt[1:])]
    if gaps:
        m = sum(gaps) / len(gaps)
        check['dispatch_gaps_s'] = {'n': len(dt), 'first': dt[0], 'mean': m, 'max': max(gaps), 'min': min(gaps),
                                    'cv': (sum((g - m) ** 2 for g in gaps) / len(gaps)) ** .5 / m,
                                    'per_hour': [sum(1 for t in dt if h * 3600 <= t < (h + 1) * 3600) for h in range(8)]}
    check['last_staged_s'] = max((e['demo_time_s'] for e in ev if e['state'] == 'FINISHED_TROLLEY_STAGED'), default=None)
    check['finished_agvs_in_report'] = [a for a in getattr(K.tracker, 'agvs', {}) if str(a).startswith('finished_')]
check['report'] = {k: res.get(k) for k in ('lo_tuyen_agv', 'giao_thong_agv', 'ton_kho')}
(OUT / 'fo_check.json').write_text(json.dumps(check, ensure_ascii=False, indent=1, default=str), encoding='utf-8')
print('FO CHECK', json.dumps({k: v for k, v in check.items() if k not in ('first_events',)}, ensure_ascii=False, default=str)[:3000])
