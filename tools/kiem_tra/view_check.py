"""Run File 31 (run_tong_hop.py --view) through its normal flow WITHOUT Gazebo: same controller mode as the 3D view
(not --fast: every worker / AGV motion is stepped), poses are not transmitted (--no-gz).
args: ROOT OUT SIM_SECONDS SPEED.  Checks after the run: P1 / U1 / U2 workers in motion, P1 carton handling, finished flow."""
import inspect, json, math, os, sys, time
from pathlib import Path

ROOT = Path(sys.argv[1]).resolve(); OUT = Path(sys.argv[2]).resolve()
SIM = float(sys.argv[3]); SPEED = sys.argv[4]
sys.path[:0] = [str(ROOT / 'modules' / 'tong_hop'), str(ROOT / 'modules'), str(ROOT)]
os.chdir(ROOT)
import run_tong_hop as R

src = inspect.getsource(R.load_controller)
src = src.replace("sys.argv = ['controller.py', '--continuous', '--duration', dur]",
                  f"sys.argv = ['controller.py', '--no-gz', '--continuous', '--duration', str({SIM})]")
assert '--no-gz' in src
ns = R.__dict__
exec(src, ns)
HOLD = {}
lc = ns['load_controller']
def load_controller(*a, **k):
    K = lc(*a, **k); HOLD['K'] = K
    install()
    K._flush_tx = lambda batch: None   # no Gazebo: poses are kept in K.poses only
    # animated seconds per worker id: sum of the durations of engine.move calls that move a worker model
    anim = {}; HOLD['anim'] = anim
    orig_move = K.engine.move
    async def move(targets, *a, **kw):
        names = [n for n in targets if n.startswith('op') and '_' in n]
        if names and kw.get('duration'):
            try:
                i = int(names[0][2:].split('_')[0]); anim[i] = anim.get(i, 0.) + float(kw['duration'])
            except ValueError:
                pass
        return await orig_move(targets, *a, **kw)
    K.engine.move = move
    return K
R.load_controller = load_controller
# ---- pose sampler (initial + running state): palletising cells, Z05 buffer places, finished AGVs vs static obstacles
import asyncio, pickle, numpy as np
OCC = pickle.load(open(os.environ['OCC'], 'rb'))
SAMPLES = {'bay_off': [], 'bay_ok': 0, 'z05_off': [], 'z05_ok': 0, 'fagv_hit': [], 'fagv_n': 0, 'n': 0}
def install():
  from finished_outbound import FinishedOutbound
  start0 = FinishedOutbound.start
  def start(self):
      tasks = start0(self)
      k = self.k
      import cad52_station_points as P
      FF = k.LG.FF
      cells = [s[:2] for s in k.INBOUND_PICKUP_SLOTS]
      spots = FF.unpack_station_spots()
      rects = [FF.unpack_station_rect(sp) for sp in spots]
      prev = {}
      async def sample():
          while not k.STOP_REQUESTED:
              SAMPLES['n'] += 1
              t = k.scheduler.time
              for n, p in list(k.poses.items()):
                  if not n.startswith('pallet') or len(p) < 3:
                      continue
                  still = prev.get(n) == p; prev[n] = p
                  if abs(p[2]) < .05 and -5.3 < p[0] < -.8 and -3.4 < p[1] < -.6 and still:
                      d = min(math.dist(p[:2], c) for c in cells)
                      if d > .05: SAMPLES['bay_off'].append((round(t), n, p[:2]))
                      else: SAMPLES['bay_ok'] += 1
                  for f, lv in enumerate(FF.LEVELS[1:], 2):
                      if abs(p[2] - lv) < .05 and abs(p[0] - FF.UNPACK_X) < 1.2 and still and 10 < p[1] < 40:
                          if any(r[0] <= p[0] <= r[2] and r[1] <= p[1] <= r[3] for r in rects): SAMPLES['z05_ok'] += 1
                          else: SAMPLES['z05_off'].append((round(t), n, p[:3]))
              for n, p in list(k.poses.items()):
                  if not n.startswith('finished_agv_') or p[2] < -50: continue
                  f = min(range(4), key=lambda i: abs(p[2] - FF.LEVELS[i])) + 1
                  if abs(p[2] - FF.LEVELS[f - 1]) > .3: continue   # in a lift between floors
                  SAMPLES['fagv_n'] += 1
                  g = OCC[f]; ix = int((p[0] + 56) / .1); iy = int((p[1] + 14) / .1); r = 3
                  if 0 <= iy - r and iy + r < g.shape[0] and 0 <= ix - r and ix + r < g.shape[1] and g[iy - r:iy + r + 1, ix - r:ix + r + 1].any():
                      SAMPLES['fagv_hit'].append((round(t), n, f, round(p[0], 2), round(p[1], 2)))
              await k.engine.until(t + 2.)
      tasks.append(asyncio.create_task(sample()))
      return tasks
  FinishedOutbound.start = start
orig_main = None
sys.argv = ['run_tong_hop.py', '--view', '--days', '1', '--out', str(OUT)]
cfg_path = ROOT / 'modules' / 'tong_hop' / 'tong_hop_config.json'
cfg = json.loads(cfg_path.read_text(encoding='utf-8'))
orig_read = R.read_json
def read_json(p):
    d = orig_read(p)
    if Path(p).name == 'tong_hop_config.json':
        d = dict(d); d['view_speed_multiplier'] = float(SPEED)
    return d
R.read_json = read_json
t0 = time.perf_counter()
R.main()
K = HOLD['K']
ev = K.events
def count(state, **kw):
    return sum(1 for e in ev if e.get('state') == state and all(e.get(a) == b for a, b in kw.items()))
res = {'sim_end_s': K.scheduler.time, 'wall_s': time.perf_counter() - t0,
       'p1_packed': count('P1_PACKED_CARTON_COMPLETED'), 'u1_placed': count('CARTON_PLACED_ON_RACK'),
       'u2_placed': count('U2_CARTON_PLACED_ON_RACK'),
       'fo': getattr(getattr(K, 'FINISHED_OUTBOUND', None), 'stats', None)}
# worker motion: animated share of the run per group (U1 ids 110..149, U2 310..349, P1 440..599)
T = max(1., K.scheduler.time)
anim = HOLD['anim']
def share(lo, hi):
    v = [s / T for i, s in anim.items() if lo <= i < hi]
    return {'workers': len(v), 'avg_animated_share': round(sum(v) / len(v), 3) if v else None,
            'min': round(min(v), 3) if v else None, 'max': round(max(v), 3) if v else None}
res['animated'] = {'u1': share(110, 150), 'u2': share(310, 350), 'p1': share(440, 600)}
busy = {}
for key, w in K.tracker.workers.items():
    for grp in ('u1_', 'u2_', 'p1_'):
        if key.startswith(grp):
            busy.setdefault(grp, []).append(w.get('active_pct', 0.))
res['tracker_busy_pct'] = {g: round(sum(v) / len(v), 1) for g, v in busy.items()}
disp = sorted(e['demo_time_s'] for e in ev if e.get('state') == 'FINISHED_AGV_DISPATCHED')
full = sorted(e['demo_time_s'] for e in ev if e.get('state') == 'FINISHED_TROLLEY_PICKED_UP')
res['fo_dispatch_times'] = disp[:60]
res['p1_visit_records'] = len(K.P1_VISIT_RECORDS) if hasattr(K, 'P1_VISIT_RECORDS') else None
res['samples'] = {k: (v if not isinstance(v, list) else {'n': len(v), 'first': v[:15]}) for k, v in SAMPLES.items()}
(OUT / 'headless_check.json').write_text(json.dumps(res, ensure_ascii=False, indent=1, default=str), encoding='utf-8')
print('HEADLESS', json.dumps(res, default=str)[:3000])
