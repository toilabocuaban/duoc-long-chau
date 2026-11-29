"""3D scene of the mô phỏng tổng: the 4 modules together (dock yard, 9-level automated store, sorting belts, 4-floor
building) in one Gazebo world, small enough for a 16 GB machine.

warehouse.sdf (build_world.py, ~6,200 models) is the full scene and does not load on 16 GB. Almost 60 % of it is
floors 2-4 of the 4-floor building, which are laid out exactly like floor 1. This scene keeps every model of
warehouse.sdf (same names, poses, meshes) except the stations, workers, racks, AGVs, cartons and medicine boxes of
the floors that are not shown. The building shell, belts, spirals and floor gates of all 4 floors stay, so cartons
and pallets are still seen travelling to every floor. The simulation runs all 4 floors anyway; run_tong_hop.py
--view only sends the poses of models that exist in this scene (view_common.install_flush_filter).

  python3 build_tong_hop_world.py [--tang 1..4 | 0]     writes modules/tong_hop/tong_hop.sdf
"""
import argparse
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
for p in (ROOT, HERE.parent, HERE.parent / 'van_chuyen'):
    sys.path.insert(0, str(p))
import view_common as VC  # noqa: E402
from build_van_chuyen_world import floor_of, worker_floors  # noqa: E402

SDF_PATH = HERE / 'tong_hop.sdf'
# Light, shared parts of the building kept on every floor: shell / belts / spirals (Module 3) and the floor gates of
# the output lifts (Module 2).
ALL_FLOORS = re.compile(r'ff\d_|ff_spiral_|out_(gate|corner|link)_')
# Camera of the full scene (build_world.py): south-east of the site, looking over the docks, the store and the building.
CAMERA = (8, -50, 45, 0, .53, 1.76)


def keep(name, floor, wf):
    if not floor or ALL_FLOORS.match(name):
        return True
    f = floor_of(name, wf)
    if f is None:
        return True
    return floor in f if isinstance(f, tuple) else f == floor


def build(floor=1):
    wf = worker_floors()
    scene = VC.models(VC.full_scene())
    kept = [xml for xml, name in scene if keep(name, floor, wf)]
    title = 'Mo phong tong - 4 module' + (f' (khu 4 tang: tang {floor})' if floor else '')
    return VC.write_world(SDF_PATH, title, CAMERA, kept), len(scene)


if __name__ == '__main__':
    cfg = json.loads((HERE / 'tong_hop_config.json').read_text(encoding='utf-8'))
    ap = argparse.ArgumentParser()
    ap.add_argument('--tang', type=int, default=int(cfg.get('view_floor', 1)), help='tầng khu 4 tầng hiển thị đủ: 1..4, 0 = cả 4 tầng')
    a = ap.parse_args()
    n, total = build(a.tang)
    print(f"Generated {SDF_PATH.name}: {n} models (of {total} in warehouse.sdf), khu 4 tầng "
          f"{'tầng ' + str(a.tang) if a.tang else 'cả 4 tầng (cần trên 16 GB RAM)'}", flush=True)
