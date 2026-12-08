"""Obstacle-free access lanes of the finished-trolley AGVs (3D view, modules/tong_hop/finished_outbound.py) on the
floors of the 4-floor building: lift cabin -> AGV network and AGV network -> finished trolley of every P1 desk.

The CAD AGV network (four_floor_layout.json agv_paths) does not reach the transfer lifts ("Thang 01-04") nor the
finished trolley behind each P1 desk; without these lanes the AGV hopped straight through the U1 belts and the desks.
Lanes are searched (A*, 4-connected, turn penalty -> axis-aligned polylines like the CAD lanes) on an occupancy grid of
the static models of the built world (tong_hop.sdf), inflated by the half width of an AGV carrying a trolley, plus the
P1 racks / trolleys standing at the desks. Output: finished_agv_paths.json {network: [[x0, y0, x1, y1], ...]} - the
network "upper" (floors 2-4, controller.AGV_NET) and "floor1" (controller.AGV_NET_FLOOR1). controller.py adds them to
those networks, so the AGV plans with the same time-window reservations as the U1 / U2 / P1 AGVs.

Run after a world change:  python tools/finished_agv_paths.py modules/tong_hop/tong_hop.sdf
(the occupancy grid takes ~4 min; --grid FILE.pkl reuses one written by --save-grid)."""
import argparse
import heapq
import json
import math
import os
import pickle
import re
import struct
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'modules' / 'tong_hop'), str(ROOT / 'modules'), str(ROOT)]
os.environ['MO_PHONG_CAD52_WAREHOUSE'] = '1'

RES = .1
X0, Y0, X1, Y1 = -56., -14., 8., 54.
HALF = .45            # AGV + trolley half width (trolley .68 m wide, AGV .6 m) + margin
BAND = (.12, 1.7)     # height band above the floor that blocks a loaded AGV
MOVING = re.compile(r'^(op\d|.*agv|.*carton|.*med_|.*_med|pallet|.*trolley|.*_load|.*cargo|u[12]_rack|p1_rack|'
                    r'loose_pallet|z05_|dock_(deck|loaded|roll|wrap|carton|jack)|shuttle|fork|in_lift|out_lift|'
                    r'in_counter|out_counter|finished_(agv|trolley|load|staged|push|lift_\d)|manual_(trolley|load)|'
                    r'k04_stock|k06_trolley|.*worker|bang_|bien_)')


def _stl(path):
    data = open(path, 'rb').read()
    if data[:5] == b'solid' and b'facet' in data[:400]:
        v = [list(map(float, l.split()[1:4])) for l in data.decode('ascii', 'ignore').splitlines() if l.strip().startswith('vertex')]
        return np.array(v, float).reshape(-1, 3, 3)
    n = struct.unpack('<I', data[80:84])[0]
    a = np.frombuffer(data[84:84 + n * 50], dtype=np.dtype([('n', '<3f4'), ('v', '<9f4'), ('a', '<u2')]))
    return a['v'].astype(float).reshape(-1, 3, 3)


def _pose(text):
    v = [float(t) for t in (text or '0 0 0 0 0 0').split()]
    return v + [0.] * (6 - len(v))


def _tf(tri, p):
    x, y, z, _, _, yaw = p
    c, s = math.cos(yaw), math.sin(yaw)
    out = tri.copy()
    out[..., 0] = c * tri[..., 0] - s * tri[..., 1] + x
    out[..., 1] = s * tri[..., 0] + c * tri[..., 1] + y
    out[..., 2] = tri[..., 2] + z
    return out


def occupancy(sdf, levels):
    """{floor: bool grid} of the static models of the world between BAND above each floor level."""
    W, H = int((X1 - X0) / RES), int((Y1 - Y0) / RES)
    grids = {f + 1: np.zeros((H, W), bool) for f in range(len(levels))}
    cache = {}
    for m in ET.parse(sdf).getroot().iter('model'):
        mp = _pose(m.findtext('pose'))
        if MOVING.match(m.get('name')) or mp[2] < -50:
            continue
        for vis in m.iter('visual'):
            uri = vis.findtext('geometry/mesh/uri')
            if not uri:
                continue
            path = re.sub(r'^/mnt/(\w)/', lambda g: g.group(1).upper() + ':/', uri)
            if path not in cache:
                try:
                    cache[path] = _stl(path)
                except OSError:
                    cache[path] = np.zeros((0, 3, 3))
            tri = cache[path]
            if not len(tri):
                continue
            tri = _tf(_tf(tri, _pose(vis.findtext('pose'))), mp)
            span = np.maximum(np.linalg.norm(tri[:, 1] - tri[:, 0], axis=1), np.linalg.norm(tri[:, 2] - tri[:, 0], axis=1))
            for f, lv in enumerate(levels):
                lo, hi = lv + BAND[0], lv + BAND[1]
                sel = (tri[:, :, 2].max(1) >= lo) & (tri[:, :, 2].min(1) <= hi)
                for t, L in zip(tri[sel], span[sel]):
                    k = int(min(200, max(2, L / RES * 1.5)))
                    u, v = np.meshgrid(np.linspace(0, 1, k), np.linspace(0, 1, k))
                    ok = u + v <= 1
                    pts = t[0] + u[ok][:, None] * (t[1] - t[0]) + v[ok][:, None] * (t[2] - t[0])
                    pts = pts[(pts[:, 2] >= lo) & (pts[:, 2] <= hi)]
                    ix = ((pts[:, 0] - X0) / RES).astype(int); iy = ((pts[:, 1] - Y0) / RES).astype(int)
                    keep = (ix >= 0) & (ix < W) & (iy >= 0) & (iy < H)
                    grids[f + 1][iy[keep], ix[keep]] = True
    return grids


def cell(x, y):
    return int(round((x - X0) / RES)), int(round((y - Y0) / RES))


def xy(c):
    return X0 + c[0] * RES, Y0 + c[1] * RES


def fill_rect(g, r, value=True):
    a, b = cell(r[0], r[1]); c, d = cell(r[2], r[3])
    g[max(0, b):d + 1, max(0, a):c + 1] = value


def inflate(g, radius):
    k = int(math.ceil(radius / RES))
    out = g.copy()
    ys, xs = np.nonzero(g)
    for dy in range(-k, k + 1):
        for dx in range(-k, k + 1):
            if dx * dx + dy * dy > k * k:
                continue
            yy, xx = ys + dy, xs + dx
            ok = (yy >= 0) & (yy < g.shape[0]) & (xx >= 0) & (xx < g.shape[1])
            out[yy[ok], xx[ok]] = True
    return out


def astar(blocked, start, goals, turn=8.):
    """4-connected A* from start to any goal cell; cost = steps + turn penalty. Returns the cell list or None."""
    goal_list = list(goals)
    if not goal_list:
        return None
    gx = np.array([g[0] for g in goal_list]); gy = np.array([g[1] for g in goal_list])

    def h(c):
        return int(np.min(np.abs(gx - c[0]) + np.abs(gy - c[1])))
    H, W = blocked.shape
    best = {(start, None): 0.}
    heap = [(h(start), 0., start, None)]
    came = {}
    seen = set()
    while heap:
        _, cost, c, d = heapq.heappop(heap)
        if (c, d) in seen:
            continue
        seen.add((c, d))
        if c in goals:
            path = [c]; key = (c, d)
            while key in came:
                key = came[key]; path.append(key[0])
            return path[::-1]
        for nd, (dx, dy) in enumerate(((1, 0), (-1, 0), (0, 1), (0, -1))):
            n = (c[0] + dx, c[1] + dy)
            if not (0 <= n[0] < W and 0 <= n[1] < H) or blocked[n[1], n[0]]:
                continue
            nc = cost + 1 + (turn if d is not None and nd != d else 0)
            if nc < best.get((n, nd), 1e18):
                best[(n, nd)] = nc; came[(n, nd)] = (c, d)
                heapq.heappush(heap, (nc + h(n), nc, n, nd))
    return None


def polyline(cells):
    """Cell path -> corner points (axis-aligned polyline)."""
    pts = [cells[0]]
    for a, b, c in zip(cells, cells[1:], cells[2:]):
        if (b[0] - a[0], b[1] - a[1]) != (c[0] - b[0], c[1] - b[1]):
            pts.append(b)
    pts.append(cells[-1])
    return [xy(p) for p in pts]


def network_cells(segs, blocked):
    out = {}
    for s in segs:
        n = max(1, int(math.dist(s[:2], s[2:]) / RES))
        for k in range(n + 1):
            x = s[0] + (s[2] - s[0]) * k / n; y = s[1] + (s[3] - s[1]) * k / n
            c = cell(x, y)
            if 0 <= c[1] < blocked.shape[0] and 0 <= c[0] < blocked.shape[1] and not blocked[c[1], c[0]]:
                out[c] = (x, y)
    return out


def lanes(grid, segs, lifts, desks, others):
    """Access lanes [(x0, y0, x1, y1)] from every lift and to every desk trolley, joined to the network `segs`."""
    base = grid.copy()
    for r in others:
        fill_rect(base, r)
    out, report = [], {}
    for name, (x, y), keep_free in [(f'lift{i + 1}', p, r) for i, (p, r) in enumerate(lifts)] + \
                                     [(f'p1_{i + 1}', p, r) for i, (p, r) in enumerate(desks)]:
        g = base.copy()
        fill_rect(g, keep_free, False)            # the target itself (trolley / lift cabin) is free
        blocked = inflate(g, HALF)
        fill_rect(blocked, keep_free, False)
        goals = network_cells(segs, blocked)
        path = astar(blocked, cell(x, y), goals)
        if path is None:
            report[name] = 'KHÔNG TÌM ĐƯỢC'
            continue
        pts = polyline(path)
        pts[0] = (x, y)
        pts[-1] = goals[path[-1]]                 # exactly on the network segment (junction)
        # keep the polyline axis-aligned after snapping the end points
        fixed = [pts[0]]
        for p in pts[1:]:
            q = fixed[-1]
            if abs(p[0] - q[0]) > 1e-6 and abs(p[1] - q[1]) > 1e-6:
                fixed.append((p[0], q[1]) if abs(p[0] - q[0]) < abs(p[1] - q[1]) else (q[0], p[1]))
            fixed.append(p)
        segs_new = [(round(a[0], 3), round(a[1], 3), round(b[0], 3), round(b[1], 3))
                    for a, b in zip(fixed, fixed[1:]) if math.dist(a, b) > 1e-6]
        out += segs_new
        report[name] = round(sum(math.dist(a, b) for a, b in zip(fixed, fixed[1:])), 2)
    return out, report


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('sdf', nargs='?', default=str(ROOT / 'modules' / 'tong_hop' / 'tong_hop.sdf'))
    ap.add_argument('--grid'); ap.add_argument('--save-grid')
    ap.add_argument('--out', default=str(ROOT / 'finished_agv_paths.json'))
    a = ap.parse_args()
    # same station layout as the run (File 29 / 31): bo_tri sets the P1 desks per floor before the scene is imported
    import run_tong_hop as R
    import bo_tri
    mods, _, _ = R.load_inputs({})
    bo_tri.apply(mods['van_chuyen'], mods['sorting'])
    import loose_goods as LG
    import agv_network as AN
    import four_floor_scene as FF
    from finished_outbound import LIFTS
    levels = list(FF.LEVELS)
    grids = pickle.load(open(a.grid, 'rb')) if a.grid else occupancy(a.sdf, levels)
    if a.save_grid:
        pickle.dump(grids, open(a.save_grid, 'wb'))
    # P1 rack + both trolleys of every desk stand there all the time: obstacles, except the target trolley.
    def rect(x, y, hx, hy):
        return (x - hx, y - hy, x + hx, y + hy)
    desks, others = [], []
    for st in range(len(LG.P1_STATIONS)):
        fx, fy, fyaw = FF.p1_finished_trolley_xy_yaw(st)
        ex, ey, eyaw = FF.p1_trolley_xy_yaw(st)
        hx, hy = (.34, .54) if abs(math.sin(fyaw)) > .5 else (.54, .34)
        desks.append(((fx, fy), rect(fx, fy, hx + .05, hy + .05)))
        others.append(rect(ex, ey, hx, hy))
        rx, ry = LG.p1_rack_pose(2, st)[:2]
        others.append(rect(rx, ry, .5, .5))
    lifts = [((x, y), rect(x, y, 1.05, 1.0)) for x, y in LIFTS]
    result = {'_source': 'tools/finished_agv_paths.py (A* on tong_hop.sdf, half width %.2f m)' % HALF}
    for key, floor, segs in (('upper', 2, AN.segments()), ('floor1', 1, AN.segments(1))):
        if floor == 1:
            g = grids[1].copy()
        else:   # floors 2-4 share one network: a lane must be free on every one of them
            g = np.logical_or.reduce([grids[f] for f in range(2, len(levels) + 1)])
        result[key], rep = lanes(g, segs, lifts, desks, others)
        print(key, rep)
    Path(a.out).write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding='utf-8')
    print('ghi', a.out)


if __name__ == '__main__':
    main()
