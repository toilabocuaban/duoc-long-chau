"""Replay recorded Network.route queries with the old (snapshot) and new agv_network implementations.
args: OLD_SRC NEW_SRC routes.pkl"""
import importlib.util, pickle, sys, time, types
OLD, NEW, PKL = sys.argv[1:4]
sys.modules['four_floor_scene'] = types.ModuleType('four_floor_scene')   # agv_network imports it only for segments()
def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path + '/agv_network.py')
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); return m
old, new = load(OLD, 'an_old'), load(NEW, 'an_new')
data = pickle.load(open(PKL, 'rb'))
def make(mod, nd):
    net = mod.Network.__new__(mod.Network)
    net.pos = nd['pos']; net.adj = {k: set(v) for k, v in nd['adj'].items()}
    # keep the adjacency iteration order of the run: rebuild each set by inserting in the recorded order
    net._cache = {}
    if hasattr(net, '_edges_of'): net._edges = {}
    return net
res = {}
for label, mod in (('old', old), ('new', new)):
    nets = {i: make(mod, nd) for i, nd in data['nets'].items()}
    t = time.perf_counter(); out = []
    for nid, a, b, hit, _ in data['queries']:
        out.append(tuple(nets[nid].route(a, b)))
    res[label] = (time.perf_counter() - t, out)
same = sum(1 for x, y in zip(res['old'][1], res['new'][1]) if x == y)
print('queries', len(data['queries']), 'identical', same, 'old_s', round(res['old'][0], 2), 'new_s', round(res['new'][0], 2),
      'speedup', round(res['old'][0] / max(1e-9, res['new'][0]), 2))
