"""3D scene of the mô phỏng tổng: the 4 modules together (dock yard, 9-level automated store, sorting belts, 4-floor
building) in one Gazebo world, small enough for the 24 GB given to WSL.

warehouse.sdf (build_world.py, ~6,200 models) is the full scene. Gazebo Harmonic needs about 3 MB in the server and
3.5 MB in the GUI for every model, whatever its geometry (measured: boxes instead of meshes, one visual per model or
nested models change nothing), so the full scene needs over 40 GB. 3,680 of its models are the cartons and medicine
boxes of the 4-floor building (U1 / U2 / P1 racks, P1 trolleys, Zone 05 pallets).

Default (view_floor 0): all 4 floors of the building are shown with every station, worker, AGV, rack, trolley and
Kho 04 stock, and a share (view_ty_le_hang_moi_tang) of the carton / medicine-box models of each group (one rack,
one trolley, the Zone 05 pool of a floor): slot k of a group of n is kept when k < round(share x n). The other
cartons and boxes still move in the simulation but are not drawn. view_floor 1..4: that floor in full and only the
shell, belts, spirals and floor gates of the others (the earlier scene).

Model names, poses and meshes are those of warehouse.sdf; run_tong_hop.py --view only sends the poses of models that
exist in this scene (view_common.install_flush_filter).

  python3 build_tong_hop_world.py [--tang 0..4] [--ty-le 0..1]     writes modules/tong_hop/tong_hop.sdf
"""
import argparse
import collections
import json
import math
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
for p in (ROOT, HERE.parent, HERE.parent / 'van_chuyen'):
    sys.path.insert(0, str(p))
import bo_tri  # noqa: E402


def _module_config(path):
    return {k: v for k, v in json.loads(path.read_text(encoding='utf-8')).items() if not k.startswith('_')}


# Layout counts of the module configs (AGVs, Zone 05 workers) before loose_goods / four_floor_scene are imported.
bo_tri.apply(_module_config(HERE.parent / 'van_chuyen' / 'van_chuyen_config.json'),
             _module_config(HERE.parent / 'sorting' / 'sorting_config.json'))
import loose_goods as LG  # noqa: E402
import view_common as VC  # noqa: E402
from build_van_chuyen_world import floor_of, worker_floors  # noqa: E402

SDF_PATH = HERE / 'tong_hop.sdf'
# Light, shared parts of the building kept on every floor: shell / belts / spirals (Module 3) and the floor gates of
# the output lifts (Module 2).
ALL_FLOORS = re.compile(r'ff\d_|ff_spiral_|out_(gate|corner|link)_')
# Carton / medicine-box models of the 4-floor building; the last number of the name is the slot in its group.
ITEM = re.compile(r'(?:u1_med|u2_med|p1_med|p1_carton|z05_carton)_[\d_]*\d$')
# Carton pools of the docks (cartons on a truck / loose pallet, per dock) and of the sorting belts (taken in turn from a
# free queue): only a share of each pool is drawn; the others still move in the simulation.
POOL = re.compile(r'(?:carton|dock_carton_\d+)_\d+$')
# Camera of the full scene (build_world.py): south-east of the site, looking over the docks, the store and the building.
CAMERA = (8, -50, 45, 0, .53, 1.76)


def _group(name):
    head, _, k = name.rpartition('_')
    return head, int(k)


def keep_one_floor(name, floor, wf):
    if ALL_FLOORS.match(name):
        return True
    f = floor_of(name, wf)
    if f is None:
        return True
    return floor in f if isinstance(f, tuple) else f == floor


AGV = re.compile(r'(u1|u2|p1)_agv_(\d+)_(\d+)$')
Z05_JACK = re.compile(r'z05_jack_(\d+)_(\d+)$')
PARTS = ('torso', 'arms', 'legl', 'legr')


def _shifted(xml, name, dx, dy):
    """Copy of a model under another name, moved by (dx, dy) (keeps z and orientation)."""
    xml = re.sub(r'<model name="[^"]+">', f'<model name="{name}">', xml, count=1)
    p = _pose(xml)
    p[0] += dx
    p[1] += dy
    return re.sub(r'<pose>[^<]*</pose>', '<pose>' + ' '.join(f'{v:g}' for v in p) + '</pose>', xml, count=1)


def fit_counts(scene):
    """AGVs per floor and Zone 05 workers (+ their pallet jacks) as set in the module config (modules/bo_tri.py):
    warehouse.sdf has those of the drawing; extra ones are copies of the first, placed at their home, surplus ones go."""
    homes = {'u1': [LG.u1_rack_pose(f, b) for f in (1,) for b in LG.U1_AGV_HOME_BRANCHES],
             'u2': [LG.u2_rack_pose(f, s) for f in (1,) for s in LG.U2_AGV_HOME_STATIONS],
             'p1': [LG.p1_rack_pose(f, s) for f in (1,) for s in LG.P1_AGV_HOME_STATIONS]}
    n_z05 = len(LG.Z05_WORKERS)
    by_name = {name: xml for xml, name in scene}
    out = []
    for xml, name in scene:
        m = AGV.match(name)
        if m and int(m.group(3)) >= len(homes[m.group(1)]):
            continue
        m = Z05_JACK.match(name)
        if m and int(m.group(2)) >= n_z05:
            continue
        m = WORKER_PART.match(name)
        if m and 200 <= int(m.group(1)[2:]) < 300 and int(m.group(1)[2:]) % 10 >= n_z05:
            continue
        out.append((xml, name))
    for f in LG.floors():
        for area, hs in homes.items():
            src = by_name.get(f'{area}_agv_{f}_0')
            if src is None:
                continue
            x0, y0 = _pose(src)[:2]
            for k in range(len(hs)):
                name = f'{area}_agv_{f}_{k}'
                if name not in by_name:
                    out.append((_shifted(src, name, hs[k][0] - x0, hs[k][1] - y0), name))
        w0 = LG.z05_station(f, 0)
        for k in range(n_z05):
            wk = LG.z05_station(f, k)
            dx, dy = wk[0] - w0[0], wk[1] - w0[1]
            jack, jack0 = f'z05_jack_{f}_{k}', by_name.get(f'z05_jack_{f}_0')
            if jack not in by_name and jack0 is not None:
                out.append((_shifted(jack0, jack, dx, dy), jack))
            op, op0 = f'op{LG.z05_worker_id(f, k)}', f'op{LG.z05_worker_id(f, 0)}'
            for part in PARTS:
                if f'{op}_{part}' not in by_name and f'{op0}_{part}' in by_name:
                    out.append((_shifted(by_name[f'{op0}_{part}'], f'{op}_{part}', dx, dy), f'{op}_{part}'))
    return out


WORKER_PART = re.compile(r'(op\d+)_(torso|arms|legl|legr)$')
LIMBS = ('arms', 'legl', 'legr')


def _pose(xml):
    return [float(v) for v in re.search(r'<pose>([^<]*)</pose>', xml).group(1).split()]


def merge_workers(scene):
    """Each worker is 4 models (torso, arms, left / right leg) posed every frame. Gazebo pays per model, so in the
    light scene the limbs become visuals of the torso model, at their offset in the torso frame read from the scene:
    3 models less per worker. The worker then moves as one rigid body (run_tong_hop.py keeps it upright)."""
    parts = collections.defaultdict(dict)
    for xml, name in scene:
        m = WORKER_PART.match(name)
        if m:
            parts[m.group(1)][m.group(2)] = xml
    out = []
    for xml, name in scene:
        m = WORKER_PART.match(name)
        if not m:
            out.append((xml, name))
            continue
        op, part = m.groups()
        p = parts[op]
        if part in LIMBS and 'torso' in p:
            continue
        if part == 'torso':
            x0, y0, z0, _, _, yaw = _pose(xml)
            c, s = math.cos(yaw), math.sin(yaw)
            extra = ''
            for limb in LIMBS:
                if limb not in p:
                    continue
                x, y, z = _pose(p[limb])[:3]
                dx, dy = x - x0, y - y0
                lx, ly = dx * c + dy * s, -dx * s + dy * c          # offset in the torso frame
                for v in re.findall(r'<visual name="[^"]+">.*?</visual>', p[limb], re.S):
                    extra += re.sub(r'<visual name="([^"]+)">', lambda mm: f'<visual name="{limb}_{mm.group(1)}">'
                                    f'<pose>{lx:.4f} {ly:.4f} {z - z0:.4f} 0 0 0</pose>', v, count=1)
            xml = xml.replace('</link>', extra + '</link>', 1)
        out.append((xml, name))
    return out


def _share_of(name, floor, share, pool_share):
    """Share of the name's group that is drawn, None = not a thinned group."""
    if POOL.match(name):
        return pool_share
    if not floor and ITEM.match(name):
        return share
    return None


def build(floor=0, share=0.15, pool_share=1.0, merge=False):
    wf = worker_floors()
    scene = VC.models(VC.full_scene())
    total = len(scene)
    scene = fit_counts(scene)
    if merge:
        scene = merge_workers(scene)
    if floor:
        scene = [(xml, name) for xml, name in scene if keep_one_floor(name, floor, wf)]
        title = f'Mo phong tong - 4 module (khu 4 tang: tang {floor})'
    else:
        title = 'Mo phong tong - 4 module (khu 4 tang: ca 4 tang)'
    size = collections.Counter(_group(n)[0] for _, n in scene if ITEM.match(n) or POOL.match(n))
    kept = []
    for xml, name in scene:
        s = _share_of(name, floor, share, pool_share)
        if s is not None:
            g, k = _group(name)
            if k >= max(1, round(s * size[g])):
                continue
        kept.append(xml)
    return VC.write_world(SDF_PATH, title, CAMERA, kept), total


if __name__ == '__main__':
    cfg = json.loads((HERE / 'tong_hop_config.json').read_text(encoding='utf-8'))
    ap = argparse.ArgumentParser()
    ap.add_argument('--tang', type=int, default=int(cfg.get('view_floor', 0)), help='0 = cả 4 tầng, 1..4 = chỉ dựng đủ 1 tầng')
    ap.add_argument('--ty-le', type=float, default=float(cfg.get('view_ty_le_hang_moi_tang', 0.15)),
                    help='tỉ lệ model thùng / hộp thuốc giữ lại ở mỗi nhóm khi --tang 0')
    ap.add_argument('--ty-le-pool', type=float, default=float(cfg.get('view_ty_le_thung_dock_sorting', 1)),
                    help='tỉ lệ model thùng của dock và băng tải sorting được vẽ')
    ap.add_argument('--gop-cong-nhan', type=int, default=int(bool(cfg.get('view_gop_cong_nhan', False))),
                    help='1 = mỗi công nhân là 1 model (thân, tay, chân gộp lại), 0 = 4 model cử động riêng')
    a = ap.parse_args()
    n, total = build(a.tang, a.ty_le, a.ty_le_pool, bool(a.gop_cong_nhan))
    print(f"Generated {SDF_PATH.name}: {n} models (of {total} in warehouse.sdf), khu 4 tầng "
          f"{'tầng ' + str(a.tang) if a.tang else f'cả 4 tầng, giữ {a.ty_le:.0%} thùng / hộp thuốc mỗi nhóm'}, "
          f"thùng dock / sorting {a.ty_le_pool:.0%}. Gazebo cần khoảng {n * 6.5 / 1024:.0f} GB RAM", flush=True)
