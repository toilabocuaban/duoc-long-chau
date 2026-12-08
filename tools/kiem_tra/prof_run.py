"""Profile File 29 (run_tong_hop.py, fast) up to STOP_AT sim seconds; count engine ticks by kind.
args: ROOT OUT STOP_AT [PROFILE=1]"""
import asyncio, cProfile, inspect, os, pstats, signal, sys, textwrap, time, json
from pathlib import Path
ROOT = Path(sys.argv[1]).resolve(); OUT = Path(sys.argv[2]).resolve(); STOP_AT = float(sys.argv[3])
PROF = (sys.argv[4] if len(sys.argv) > 4 else '1') == '1'
SAMPLE = (sys.argv[4] if len(sys.argv) > 4 else '1') == '2'
sys.path[:0] = [str(ROOT / 'modules' / 'tong_hop'), str(ROOT / 'modules'), str(ROOT)]
os.chdir(ROOT)
import run_tong_hop as R
ST = {'ticks': 0, 'event': 0, 'interp_only': 0, 'idle': 0, 'items_sum': 0, 'wall_loop': 0.}
HOLD = {}
orig = R.load_controller
def load_controller(*a, **k):
    K = orig(*a, **k); HOLD['K'] = K
    src = textwrap.dedent(inspect.getsource(K.Engine.run))
    a1 = """                while self._waiters and self._waiters[0][0]<=scheduler.time+1e-6:
                    _,_,w_fut=heapq.heappop(self._waiters)
                    if not w_fut.done():w_fut.set_result(None)"""
    a1 = textwrap.dedent('    ' + a1.strip('\n')).replace('\n', '\n') if False else a1
    src_lines = src
    old = """            while self._waiters and self._waiters[0][0]<=scheduler.time+1e-6:
                _,_,w_fut=heapq.heappop(self._waiters)
                if not w_fut.done():w_fut.set_result(None)"""
    assert old in src_lines, 'waiter block'
    src_lines = src_lines.replace(old, """            _woke=False
            while self._waiters and self._waiters[0][0]<=scheduler.time+1e-6:
                _,_,w_fut=heapq.heappop(self._waiters);_woke=True
                if not w_fut.done():w_fut.set_result(None)""")
    old2 = """            active_agvs=[i for i in range(len(PARKS)) if f'agv_{i}' in changes]"""
    assert old2 in src_lines, 'agv block'
    src_lines = src_lines.replace(old2, """            _ST['ticks']+=1;_ST['items_sum']+=len(items)
            if finished or _woke:_ST['event']+=1
            elif changes:_ST['interp_only']+=1
            else:_ST['idle']+=1
""" + old2)
    ns = K.__dict__; ns['_ST'] = ST
    exec(src_lines, ns)
    K.Engine.run = ns['run']
    main0 = K.main
    async def main():
        async def stopper():
            while K.scheduler.time < 1.:   # register after the run's own tasks (else the idle engine jumps to it)
                await asyncio.sleep(0)
            await K.engine.until(STOP_AT)
            signal.raise_signal(signal.SIGINT)
        asyncio.ensure_future(stopper())
        t = time.perf_counter()
        try:
            await main0()
        finally:
            ST['wall_loop'] = time.perf_counter() - t
    K.main = main
    return K
R.load_controller = load_controller
sys.argv = ['run_tong_hop.py', '--days', '1', '--out', str(OUT)]
t0 = time.perf_counter()
if SAMPLE:
    import threading, collections
    main_id = threading.get_ident(); INC = collections.Counter(); EXC = collections.Counter(); NS = [0]; RUN = [True]
    def sampler():
        while RUN[0]:
            time.sleep(.004)
            f = sys._current_frames().get(main_id)
            if f is None: continue
            NS[0] += 1; seen = set(); top = True
            while f is not None:
                c = f.f_code; key = f'{Path(c.co_filename).name}:{c.co_name}'
                if top: EXC[key] += 1; top = False
                if key not in seen: INC[key] += 1; seen.add(key)
                f = f.f_back
    th = threading.Thread(target=sampler, daemon=True); th.start()
if PROF:
    pr = cProfile.Profile(); pr.enable()
R.main()
if PROF:
    pr.disable(); pr.dump_stats(str(OUT / 'prof.out'))
if SAMPLE:
    RUN[0] = False; th.join()
    n = NS[0]
    print('SAMPLES', n)
    print('INCLUSIVE'); [print(f'{v / n * 100:5.1f}% {k}') for k, v in INC.most_common(60)]
    print('EXCLUSIVE'); [print(f'{v / n * 100:5.1f}% {k}') for k, v in EXC.most_common(30)]
ST['wall_total'] = time.perf_counter() - t0
ST['sim_end'] = HOLD['K'].scheduler.time
ST['tasks_alive_end'] = len(asyncio.all_tasks(asyncio.new_event_loop())) if False else None
print('TICKS', json.dumps(ST))
