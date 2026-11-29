"""3D scene of Module 4 only: the 4-floor building (floors, conveyors, Kho 04, Khu 06, U1 / U2 / P1 stations, Zone 05,
AGVs, racks, trolleys, workers, cartons, medicine boxes) and the floor gates of the two output lifts.

The models are taken *verbatim* from warehouse.sdf, the scene of the full factory (build_world.py): same names, poses
and meshes, so the module scene is the full scene with the 9-level store, docks and trucks left out. The world keeps
the name "warehouse" because controller.py addresses its Gazebo services by that name; run-van_chuyen.sh opens it
on a partition of its own (module_van_chuyen) so it never meets the full model.

  python3 build_van_chuyen_world.py      writes modules/van_chuyen/van_chuyen.sdf
"""
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
SDF_PATH = HERE / 'van_chuyen.sdf'
FULL = ROOT / 'warehouse.sdf'
# Same rebuild rule as run.sh: warehouse.sdf is regenerated when one of its sources is newer.
SOURCES = ['config.json', 'build_world.py', 'cad_scene.py', 'equipment_visuals.py', 'four_floor_scene.py', 'four_floor_layout.json',
           'sdf_parts.py', 'loose_goods.py', 'truck_scene.py', 'dock_layout.json', 'dock_flow.py']
KEEP_PREFIX = ('ff', 'u1_', 'u2_', 'p1_', 'k04_', 'k06_', 'z05_', 'carton_', 'pallet_pool_', 'out_gate_', 'out_corner_', 'out_link_')


def full_scene():
    stale = not FULL.exists() or any((ROOT / s).exists() and (ROOT / s).stat().st_mtime > FULL.stat().st_mtime for s in SOURCES)
    if stale or re.search(r'<uri>[A-Za-z]:[\\/]', FULL.read_text(encoding='utf-8', errors='ignore')[:2_000_000]):
        print('Dựng lại warehouse.sdf của mô hình tổng (build_world.py)...', flush=True)
        subprocess.run([sys.executable, 'build_world.py'], cwd=ROOT, check=True)
    return FULL.read_text(encoding='utf-8')


def worker_ids():
    """Animated workers of the 4-floor building (U1, Zone 05, U2, P1); the two floor-1 loose-goods operators belong to Module 3."""
    import loose_goods as LG
    ids = set()
    for f in LG.floors():
        ids |= {LG.u1_worker_id(f, b) for b in range(len(LG.BRANCHES))}
        ids |= {LG.z05_worker_id(f, z) for z in range(len(LG.Z05_WORKERS))}
        ids |= {LG.u2_worker_id(f, u) for u in range(len(LG.U2_WORKERS))}
        ids |= {LG.p1_worker_id(f, s) for s in range(len(LG.P1_STATIONS))}
    return ids


def keep(name, ids):
    m = re.match(r'op(\d+)_', name)
    if m:
        return int(m.group(1)) in ids
    if re.fullmatch(r'pallet_\d+', name):        # warehouse pallets that arrive at the gates (pool of the full model)
        return True
    return name.startswith(KEEP_PREFIX)


def floor_of(name, worker_floor):
    """Floor (1..4) a model belongs to, or None for objects shared by all floors (cartons, pallets, return decks)."""
    m = re.match(r'op(\d+)_', name)
    if m:
        return worker_floor.get(int(m.group(1)))
    m = (re.match(r'ff(\d)_', name) or re.match(r'(?:u1|u2|p1)_[a-z]+_(\d+)_', name)
         or re.match(r'(?:k04_stock|k06_trolley|z05_jack|z05_deck|z05_carton)_(\d+)_', name))
    if m:
        return int(m.group(1))
    m = re.match(r'out_(?:gate|corner|link)_\d+_(\d+)$', name)
    if m:
        return int(m.group(1)) + 1
    m = re.match(r'ff_spiral_(\d+)_(\d+)$', name)
    if m:
        return (int(m.group(1)), int(m.group(2)))
    return None


def worker_floors():
    import loose_goods as LG
    out = {}
    for f in LG.floors():
        for wid in ([LG.u1_worker_id(f, b) for b in range(len(LG.BRANCHES))] + [LG.z05_worker_id(f, z) for z in range(len(LG.Z05_WORKERS))]
                    + [LG.u2_worker_id(f, u) for u in range(len(LG.U2_WORKERS))] + [LG.p1_worker_id(f, s) for s in range(len(LG.P1_STATIONS))]):
            out[wid] = f
    return out


def on_floor(name, floor, worker_floor, carton_pool):
    if not floor:
        return True
    f = floor_of(name, worker_floor)
    if f is None:
        m = re.fullmatch(r'carton_(\d+)', name)
        return not m or int(m.group(1)) < carton_pool
    return floor in f if isinstance(f, tuple) else f == floor


def build(floor=0, carton_pool=10**9):
    text = full_scene()
    ids = worker_ids()
    wf = worker_floors()
    models = re.findall(r'(<model name="([^"]+)">.*?</model>)', text, flags=re.S)
    kept = [m for m, name in models if keep(name, ids) and on_floor(name, floor, wf, carton_pool)]
    import loose_goods as LG
    z_cam = LG.LEVELS[floor - 1] if floor else 0.0
    # Camera south-west of the building, looking at the four stacked floors.
    header = '''<?xml version="1.0"?><sdf version="1.9"><world name="warehouse">
<physics name="physics" type="ignored"><max_step_size>0.05</max_step_size><real_time_factor>1</real_time_factor></physics>
<plugin filename="gz-sim-physics-system" name="gz::sim::systems::Physics"/>
<plugin filename="gz-sim-user-commands-system" name="gz::sim::systems::UserCommands"/>
<plugin filename="gz-sim-scene-broadcaster-system" name="gz::sim::systems::SceneBroadcaster"/>
<scene><ambient>.55 .55 .55 1</ambient><background>.72 .76 .80 1</background><shadows>false</shadows></scene>
<light name="sun" type="directional"><pose>0 0 40 0 0 0</pose><diffuse>.9 .9 .9 1</diffuse><direction>-.3 .2 -1</direction><cast_shadows>false</cast_shadows></light>
<gui fullscreen="false"><plugin filename="MinimalScene" name="3D View"><gz-gui><title>Module 4 - Van chuyen</title><property type="bool" key="showTitleBar">false</property><property type="string" key="state">docked</property></gz-gui><engine>ogre</engine><scene>scene</scene><ambient_light>.55 .55 .55</ambient_light><background_color>.72 .76 .80</background_color><camera_pose>-25 -2 __CAMZ__ 0 .80 1.5708</camera_pose><camera_clip><near>0.1</near><far>__FAR__</far></camera_clip></plugin>__PLUGINS__<plugin filename="WorldControl" name="World control"/></gui>
<model name="m4_ground"><static>true</static><link name="body"><visual name="g"><pose>-20 15 -.13 0 0 0</pose><geometry><box><size>110 90 .2</size></box></geometry><material><ambient>.55 .58 .60 1</ambient><diffuse>.55 .58 .60 1</diffuse></material></visual></link></model>
'''
    from sdf_parts import CAMERA_FAR_CLIP
    plugins = ''.join(f'<plugin filename="{f}" name="{n}"><gz-gui><property type="string" key="state">docked_collapsed</property></gz-gui></plugin>'
                      for f, n in (('GzSceneManager', 'Scene Manager'), ('CameraTracking', 'Camera Tracking'),
                                   ('InteractiveViewControl', 'View control'), ('WorldStats', 'World stats')))
    header = (header.replace('__FAR__', str(CAMERA_FAR_CLIP)).replace('__PLUGINS__', plugins)
              .replace('__CAMZ__', f'{z_cam + 34:.2f}'))   # south of the stations / Kho 04 (x -47..-2, y 13..47), looking north
    SDF_PATH.write_text(header + ''.join(kept) + '</world></sdf>', encoding='utf-8')
    return len(kept), len(models)


if __name__ == '__main__':
    import argparse
    import json
    cfg = json.loads((HERE / 'van_chuyen_config.json').read_text(encoding='utf-8'))
    ap = argparse.ArgumentParser()
    ap.add_argument('--tang', type=int, default=int(cfg.get('view_floor', 1)), help='1..4, 0 = cả 4 tầng')
    a = ap.parse_args()
    n, total = build(a.tang, int(cfg.get('view_carton_pool', 200)))
    print(f"Generated {SDF_PATH.name}: {n} models (of {total} in warehouse.sdf), {'tầng ' + str(a.tang) if a.tang else 'cả 4 tầng'}")
