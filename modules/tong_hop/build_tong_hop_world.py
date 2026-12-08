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

  python3 build_tong_hop_world.py [--tang 0..4] [--ty-le 0..1] [--bien-ten 0|1]     writes modules/tong_hop/tong_hop.sdf

Area name boards (bien_ten.py) hang on every floor drawn and above the equipment outside the building; flow
boards per area (bang_nang_suat.py) show only the output of each area (done / plan, mean per hour, no speeds) on number
drums rolled by run_tong_hop.py --view.
"""
import argparse
import collections
import json
import math
import os
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
for p in (ROOT, HERE.parent, HERE.parent / 'van_chuyen'):
    sys.path.insert(0, str(p))
import bo_tri  # noqa: E402

# Select the same warehouse map as the integrated controller.
os.environ['MO_PHONG_CAD52_WAREHOUSE'] = '1'


def _module_config(path):
    return {k: v for k, v in json.loads(path.read_text(encoding='utf-8')).items() if not k.startswith('_')}


# Layout counts of the module configs (AGVs, Zone 05 workers) before loose_goods / four_floor_scene are imported.
VIEW_CONFIG = json.loads((HERE / 'tong_hop_config.json').read_text(encoding='utf-8'))
VC_CONFIG = _module_config(HERE.parent / 'van_chuyen' / 'van_chuyen_config.json')
VC_CONFIG.update(VIEW_CONFIG.get('view_picking') or {})
bo_tri.apply(VC_CONFIG, _module_config(HERE.parent / 'sorting' / 'sorting_config.json'))
import loose_goods as LG  # noqa: E402
import view_common as VC  # noqa: E402
from build_van_chuyen_world import floor_of, worker_floors  # noqa: E402

SDF_PATH = HERE / 'tong_hop.sdf'
# Light, shared parts of the building kept on every floor: shell / belts / spirals (Module 3) and the floor gates of
# the output lifts (Module 2).
ALL_FLOORS = re.compile(r'ff\d_|ff_spiral_|out_(gate|corner|link)_')
# Carton / medicine-box models eligible for sampling; floor-4 tote contents
# and floor-4 packing cartons are exempted in _share_of.
ITEM = re.compile(r'(?:u1_med|u2_med|p1_med|p1_carton|z05_carton)_[\d_]*\d$')
# Sample cartons at receiving docks. Sorting carton IDs are all kept so
# the unpack animation cannot pick up a model deleted from the scene.
POOL = re.compile(r'dock_carton_\d+_\d+$')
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
    if name.startswith(('u1_med_4_', 'u2_med_4_', 'p1_carton_4_')):
        return None
    if not floor and ITEM.match(name):
        return share
    return None


def build(floor=0, share=0.15, pool_share=1.0, merge=False, signs=True, boards=True):
    wf = worker_floors()
    # The shared warehouse cache deliberately discards the module layout
    # settings. Build a separate source scene with the same settings as File 29.
    source_path = HERE / 'tong_hop_source.sdf'
    kho = _module_config(HERE.parent / 'kho_tu_dong' / 'kho_config.json')
    env = dict(os.environ, MO_PHONG_WORLD_OUTPUT=str(source_path),
               MO_PHONG_CAD521_OUTBOUND='1',
               MO_PHONG_WORLD_STOCK_COUNT=str(kho['initial_stock_pallets']),
               MO_PHONG_WORLD_STOCK_SHARE=str(share))
    subprocess.run([sys.executable, 'build_world.py'], cwd=ROOT, env=env, check=True)
    scene = VC.models(source_path.read_text(encoding='utf-8'))
    total = len(scene)
    scene = fit_counts(scene)
    # Integrated GP scenario: replace manual jacks with one forklift + charger per floor.
    import four_floor_scene as FF
    scene = [(xml, name) for xml, name in scene if not Z05_JACK.fullmatch(name)]
    forklift = FF.merge_boxes('gp_unpack_forklift', FF.place(FF.f4_parts(), 0, 0, 0))
    for f in LG.floors():
        home = (*FF.Z05_FORKLIFT_HOME, LG.LEVELS[f - 1], 0.)   # = pallet_agv.PalletAGV.home
        if not floor or floor == f:
            name = f'z05_forklift_{f}'
            scene.append((FF.model(name, home, forklift), name))
            name = f'z05_forklift_charger_{f}'
            charger = FF.place([(-.65, 0, .5, .25, .5, 1., '.15 .35 .65 1', 0)], 0, 0, 0)
            scene.append((FF.model(name, home, charger), name))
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
        if VC_CONFIG.get('p1_rack_visits_per_floor_per_shift') and name.startswith(('p1_rack_', 'p1_med_')):
            # A goods-to-person desk is empty until a loaded Kho 04 rack arrives.
            continue
        s = _share_of(name, floor, share, pool_share)
        if s is not None:
            g, k = _group(name)
            if k >= max(1, round(s * size[g])):
                continue
        kept.append(xml)
    if signs:   # area name boards (bien_ten.py): one static model
        import bien_ten
        sign = bien_ten.model((floor,) if floor else tuple(LG.floors()))
        if sign:
            kept.append(sign)
    if json.loads((HERE / 'tong_hop_config.json').read_text(encoding='utf-8')).get('view_logo', True):
        import logo_etek      # company logo board: one static model
        kept.append(logo_etek.model((floor,) if floor else tuple(LG.floors())))
    import bang_nang_suat
    if boards:  # flow boards per area with live number drums (bang_nang_suat.py): output only, no speeds
        kept += bang_nang_suat.models(LG, (floor,) if floor else tuple(LG.floors()))
    elif bang_nang_suat.SPEC.exists():
        bang_nang_suat.SPEC.unlink()
    from finished_outbound import models as finished_outbound_models
    kept.extend(finished_outbound_models(FF, LG))
    from manual_sorting import models as manual_sorting_models
    kept.extend(manual_sorting_models(FF, (floor,) if floor else (2, 3)))
    kept.extend(display_pallets(kept))
    return VC.write_world(SDF_PATH, title, CAMERA, kept), total


def display_pallets(kept):
    """Spare pallet models pallet_hien_<k>, hidden under the ground, with the look of the stock pallets. The scene draws
    only a share of the stock (MO_PHONG_WORLD_STOCK_SHARE) and none of the pallets made during the run (pallet_x_*):
    while such a pallet is out of its rack cell, view_pallet.py shows it with one of these models."""
    n = int(json.loads((HERE / 'tong_hop_config.json').read_text(encoding='utf-8')).get("view_so_pallet_hien_thi", 60))
    template = next((x for x in kept if x.startswith('<model name="pallet_out_')), None)
    if template is None or n <= 0:
        return []
    name = re.match(r'<model name="([^"]+)"', template).group(1)
    out = []
    for k in range(n):
        x = template.replace(f'<model name="{name}"', f'<model name="pallet_hien_{k}"', 1)
        out.append(re.sub(r'<pose>[^<]*</pose>', '<pose>0 0 -60 0 0 0</pose>', x, count=1))
    print(f'pallet hiển thị (xuất / nhập trong ca): {n} model', flush=True)
    return out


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
    ap.add_argument('--bien-ten', type=int, default=int(bool(cfg.get('view_bien_ten_khu', True))),
                    help='1 = treo biển tên từng khu trong cảnh 3D (bien_ten.py), 0 = không')
    ap.add_argument('--bang-thong-so', type=int, default=int(bool(cfg.get('view_bang_thong_so', True))),
                    help='1 = bảng thông số thiết bị có số chạy trực tiếp (bang_thong_so.py), 0 = không')
    a = ap.parse_args()
    n, total = build(a.tang, a.ty_le, a.ty_le_pool, bool(a.gop_cong_nhan), bool(a.bien_ten), bool(a.bang_thong_so))
    print(f"Generated {SDF_PATH.name}: {n} models (of {total} in warehouse.sdf), khu 4 tầng "
          f"{'tầng ' + str(a.tang) if a.tang else f'cả 4 tầng, giữ {a.ty_le:.0%} ở các nhóm hàng có lấy mẫu'}, "
          f"thùng tại dock {a.ty_le_pool:.0%}, box trên băng tải sorting 100%. "
          f"Gazebo cần khoảng {n * 6.5 / 1024:.0f} GB RAM", flush=True)
