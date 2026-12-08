"""Finished-trolley AGV routes (same planners as the run: K.AGV_TRAFFIC[floor].net / FinishedOutbound.ground.net)
checked against the static obstacle grid (obstacles.py). A loaded AGV + trolley sweeps +-HALF m around the path.
args: ROOT OBST.pkl OUTDIR"""
import json, math, os, pickle, sys
from pathlib import Path
import numpy as np

ROOT = Path(sys.argv[1]).resolve(); OB = pickle.load(open(sys.argv[2], 'rb')); OUT = Path(sys.argv[3])
OUT.mkdir(parents=True, exist_ok=True)
sys.path[:0] = [str(ROOT / 'modules' / 'tong_hop'), str(ROOT / 'modules'), str(ROOT)]
os.chdir(ROOT)
import run_tong_hop as R
mods, dk, c = R.load_inputs({})
K = R.load_controller(c, mods, 1, .5, 1)
from finished_outbound import FinishedOutbound, LIFTS, DOCKS, drop_xy
FO = FinishedOutbound(K)
HALF = float(os.environ.get('HALF', '.4'))
X0, Y0 = OB['origin']; RES = OB['res']


def hits(floor, pts, skip_ends=1.0):
    g = OB['grids'][floor]
    bad = []
    total = sum(math.dist(a, b) for a, b in zip(pts, pts[1:]))
    s0 = 0.
    for a, b in zip(pts, pts[1:]):
        L = math.dist(a, b)
        n = max(1, int(L / .05))
        for i in range(n + 1):
            s = s0 + L * i / n
            if s < skip_ends or s > total - skip_ends:
                continue
            x = a[0] + (b[0] - a[0]) * i / n; y = a[1] + (b[1] - a[1]) * i / n
            dx, dy = (b[0] - a[0]) / max(L, 1e-9), (b[1] - a[1]) / max(L, 1e-9)
            for off in np.arange(-HALF, HALF + 1e-6, .1):
                px, py = x - dy * off, y + dx * off
                ix, iy = int((px - X0) / RES), int((py - Y0) / RES)
                if 0 <= iy < g.shape[0] and 0 <= ix < g.shape[1] and g[iy, ix]:
                    bad.append((round(x, 2), round(y, 2)))
                    break
        s0 += L
    return bad


res = {}
LG = K.LG
for floor in LG.floors():
    if floor == 1 and not any(True for _ in []):
        pass
    for st in range(len(LG.P1_STATIONS)):
        sx, sy, _ = LG.FF.p1_finished_trolley_xy_yaw(st)
        for li, lxy in enumerate(LIFTS):
            pts, _ = K.AGV_TRAFFIC[floor].net.plan(lxy, (sx, sy))
            b = hits(floor, pts)
            res[f'F{floor} lift{li + 1} -> P1 desk {st + 1}'] = {'pts': [tuple(map(lambda v: round(v, 2), p)) for p in pts],
                                                              'hits': b[:6], 'n_hits': len(b)}
for li, lxy in enumerate(LIFTS):
    for d in DOCKS:
        pts, _ = FO.ground.net.plan(lxy, drop_xy(d))
        b = hits(1, pts)
        res[f'F1 lift{li + 1} -> dock {d["id"]}'] = {'pts': [tuple(round(v, 2) for v in p) for p in pts], 'hits': b[:6], 'n_hits': len(b)}
(OUT / 'routes.json').write_text(json.dumps(res, indent=1, ensure_ascii=False), encoding='utf-8')
bad = {k: v for k, v in res.items() if v['n_hits']}
print('routes', len(res), 'with hits', len(bad))
for k, v in list(bad.items())[:40]:
    print(k, v['n_hits'], v['hits'][:3], 'pts', v['pts'])

# plot each floor
import matplotlib; matplotlib.use('Agg'); import matplotlib.pyplot as plt
for floor in LG.floors():
    g = OB['grids'][floor]
    fig, ax = plt.subplots(figsize=(22, 16), dpi=70)
    ax.imshow(g, origin='lower', extent=(X0, X0 + g.shape[1] * RES, Y0, Y0 + g.shape[0] * RES), cmap='Greys')
    for k, v in res.items():
        if not k.startswith(f'F{floor} '):
            continue
        p = np.array(v['pts']); ax.plot(p[:, 0], p[:, 1], '-', color='red' if v['n_hits'] else 'green', lw=.8, alpha=.6)
    net = K.AGV_TRAFFIC[floor].net
    ax.set_xlim(-55, 25 if floor == 1 else 3); ax.set_ylim(-12, 52)
    ax.set_title(f'floor {floor}'); ax.grid(alpha=.2)
    fig.savefig(OUT / f'routes_f{floor}.png', bbox_inches='tight'); plt.close(fig)
