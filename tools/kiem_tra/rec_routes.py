"""Record every agv_network.Network.route(a, b) call of a File 29 run (up to STOP_AT sim s) + the networks.
args: ROOT OUT STOP_AT"""
import asyncio, os, pickle, signal, sys, time
from pathlib import Path
ROOT = Path(sys.argv[1]).resolve(); OUT = Path(sys.argv[2]).resolve(); STOP_AT = float(sys.argv[3])
OUT.mkdir(parents=True, exist_ok=True)
sys.path[:0] = [str(ROOT / 'modules' / 'tong_hop'), str(ROOT / 'modules'), str(ROOT)]
os.chdir(ROOT)
import run_tong_hop as R
NETS = {}; Q = []
def route(self, a, b):
    NETS.setdefault(id(self), self)
    hit = (a, b) in self._cache
    t = time.perf_counter(); r = ROUTE0[0](self, a, b)
    Q.append((id(self), a, b, hit, time.perf_counter() - t))
    return r
ROUTE0 = [None]
orig = R.load_controller
def load_controller(*a, **k):
    K = orig(*a, **k)
    import agv_network as AN
    ROUTE0[0] = AN.Network.route; AN.Network.route = route
    main0 = K.main
    async def main():
        async def stopper():
            while K.scheduler.time < 1.: await asyncio.sleep(0)
            await K.engine.until(STOP_AT); signal.raise_signal(signal.SIGINT)
        asyncio.ensure_future(stopper()); await main0()
    K.main = main
    return K
R.load_controller = load_controller
sys.argv = ['run_tong_hop.py', '--days', '1', '--out', str(OUT)]
R.main()
nets = {i: {'pos': n.pos, 'adj': {k: list(v) for k, v in n.adj.items()}} for i, n in NETS.items()}
pickle.dump({'nets': nets, 'queries': Q}, open(OUT / 'routes.pkl', 'wb'))
miss = [q for q in Q if not q[3]]
print('ROUTES calls', len(Q), 'misses', len(miss), 'miss_time', round(sum(q[4] for q in miss), 2),
      'distinct sources (miss)', len({(q[0], q[1]) for q in miss}), 'distinct targets (miss)', len({(q[0], q[2]) for q in miss}),
      'nets', {i: len(n['pos']) for i, n in nets.items()})
