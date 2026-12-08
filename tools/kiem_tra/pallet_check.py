"""File 31 flow without Gazebo, with the real view filters (view_common + view_pallet) and the model names of tong_hop.sdf:
records what would be sent to Gazebo for the outbound / inbound pallets. args: ROOT OUT SIM_SECONDS"""
import collections, inspect, json, os, re, sys
from pathlib import Path
ROOT = Path(sys.argv[1]).resolve(); OUT = Path(sys.argv[2]).resolve(); SIM = float(sys.argv[3])
OUT.mkdir(parents=True, exist_ok=True)
sys.path[:0] = [str(ROOT / 'modules' / 'tong_hop'), str(ROOT / 'modules'), str(ROOT)]
os.chdir(ROOT)
import run_tong_hop as R
names = re.findall(r'<model name="([^"]+)"', (ROOT / 'modules/tong_hop/tong_hop.sdf').read_text(encoding='utf-8'))
src = inspect.getsource(R.load_controller).replace("sys.argv = ['controller.py', '--continuous', '--duration', dur]",
      f"sys.argv = ['controller.py', '--no-gz', '--continuous', '--duration', str({SIM})]")
exec(src, R.__dict__)
lc = R.__dict__['load_controller']
H = {'max_inuse': 0, 'sent': collections.Counter(), 'samples': [], 'state': None}
def load_controller(*a, **k):
    K = lc(*a, **k)
    K.ENTITY_IDS.update({n: i + 1 for i, n in enumerate(names)})
    def recorder(batch):
        st = H['state']
        if st is not None:
            H['max_inuse'] = max(H['max_inuse'], len(st['map']))
        for n, v in batch.items():
            if n.startswith('pallet_hien_'):
                H['sent'][n] += 1
                if v[2] > -1 and len(H['samples']) < 4000:
                    H['samples'].append((round(K.scheduler.time), n, [round(x, 2) for x in v[:3]]))
    K._flush_tx = recorder
    import view_common, view_pallet
    view_common.install_flush_filter(K)
    H['state'] = view_pallet.install(K)
    H['K'] = K
    return K
R.load_controller = load_controller
read = R.read_json
def read_json(p):
    d = read(p)
    if Path(p).name == 'tong_hop_config.json':
        d = dict(d); d['view_speed_multiplier'] = 500.
    return d
R.read_json = read_json
sys.argv = ['run_tong_hop.py', '--view', '--days', '1', '--out', str(OUT / 'bao_cao')]
try:
    R.main()
finally:
    K = H['K']
    ex = sum(1 for e in K.events if e.get('state') == 'PALLET_EXIT_GATE')
    zs = collections.Counter(round(s[2][2], 1) for s in H['samples'])
    print('PALLET_CHECK', json.dumps({'pallet_exit_gate': ex, 'aliases_used': len(H['sent']), 'max_in_use': H['max_inuse'],
          'pose_msgs': sum(H['sent'].values()), 'z_levels_seen': dict(zs.most_common(8)), 'first': H['samples'][:5]}), flush=True)
