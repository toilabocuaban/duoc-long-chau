"""3D scene of Module 3 only: the 4-floor building shell (floors, carton belts, incline, spirals, sorting loops and
branches of all 4 floors), the 8 loose-pallet feed spots, the two floor-1 operators and the carton models.
Models are copied verbatim from warehouse.sdf (see modules/view_common.py). Writes modules/sorting/sorting.sdf.

  python3 build_sorting_world.py
"""
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
sys.path.insert(0, str(HERE.parent))
import view_common as VC  # noqa: E402

SDF_PATH = HERE / 'sorting.sdf'


def keep(name, op_ids):
    m = re.match(r'op(\d+)_', name)
    if m:
        return int(m.group(1)) in op_ids
    return bool(re.match(r'ff\d_|ff_spiral_', name)) or re.fullmatch(r'(loose_pallet|carton)_\d+', name) is not None


def build():
    import loose_goods as LG
    op_ids = set(range(len(LG.OPERATORS)))
    kept = [xml for xml, name in VC.models(VC.full_scene()) if keep(name, op_ids)]
    # Camera south-east of the floor-1 feed spots (x -15..-5, y -2), looking at (-14, 4): carton belt, incline, the three
    # spirals (x -6.5 / -10.4 / -14.6) and the sorting branches (x -31..-13, y ~12) of the floors above.
    return VC.write_world(SDF_PATH, 'Module 3 - Sorting', (-2, -16, 12, 0, .41, 2.11), kept)


if __name__ == '__main__':
    print(f'Generated {SDF_PATH.name}: {build()} models')
