"""Layout counts of the module configs that controller.py / four_floor_scene.py read when they are imported.

AGVs per floor, Zone 05 workers / pallet spots and the sorting pallet spots / operators fix lists built at import
time (homes, worker positions, spot groups), so they cannot be set afterwards with K.C.update like the other
parameters. The runners call apply() before `import controller`; it passes them in the environment variable
MO_PHONG_BO_TRI, which also reaches the 3D scene build of a subprocess.

Upper limits come from the drawing (four_floor_layout.json, config.json):
  AGV khu bóc thùng sau sorting  1..6 / tầng (1 per branch station)   default 2
  AGV khu bóc thùng sau xuất kho  1..6 / tầng (1 per station)          default 2
  AGV khu picking + đóng gói      1..60 / tầng (trên số trạm: nhiều AGV chung chỗ đỗ một trạm, như File 32)   default 6
  rack Kho 04 có model động       1..96 / tầng (k04_movable_racks)     default 14
  công nhân kéo pallet + hạ thùng 2..8 / tầng (1..4 per unpack zone)   default 4
  vị trí bóc pallet               2..6 / tầng                          default 6
  vị trí cấp băng sorting         1..8                                 default 8
  công nhân bốc hàng lẻ sorting   1..2                                 default 2
  trạm picking                    14..30 / tầng (15..30: dãy thứ hai GIẢ ĐỊNH, đối xứng qua lối AGV)   default 14
"""
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENV = 'MO_PHONG_BO_TRI'
VAN_CHUYEN_KEYS = ('u1_agvs_per_floor', 'u2_agvs_per_floor', 'p1_agvs_per_floor', 'z05_workers_per_floor', 'z05_spots_per_floor',
                   'p1_stations_per_floor', 'k04_movable_racks')
LIMITS = {'u1_agvs_per_floor': (1, 6), 'u2_agvs_per_floor': (1, 6), 'p1_agvs_per_floor': (1, 60), 'k04_movable_racks': (1, 96),
          'z05_workers_per_floor': (2, 8), 'z05_spots_per_floor': (2, 6), 'p1_stations_per_floor': (1, 30), 'spot_count': (1, 8), 'operator_count': (1, 2)}


def check(module):
    """ValueError when a count of the module config is outside what the drawing holds."""
    for key, (lo, hi) in LIMITS.items():
        v = module.get(key)
        if v is not None and not lo <= int(v) <= hi:
            raise ValueError(f'{key} = {v}: phải trong {lo}..{hi} (giới hạn của bản vẽ, xem modules/bo_tri.py)')


def overrides(van_chuyen=None, sorting=None):
    """{config.json key: value} of the layout counts set in the module configs (None / missing = drawing default)."""
    out = {}
    for key in VAN_CHUYEN_KEYS:
        if (van_chuyen or {}).get(key) is not None:
            out[key] = int(van_chuyen[key])
    if sorting:
        spots = json.loads((ROOT / 'config.json').read_text())['loose_pallet_spots']
        if sorting.get('spot_count') is not None:
            out['loose_pallet_spots'] = spots[:int(sorting['spot_count'])]   # = run_sorting: the spots with index < spot_count
        if sorting.get('operator_count') is not None:
            out['loose_operator_count'] = int(sorting['operator_count'])
    return out


def apply(van_chuyen=None, sorting=None):
    """Set the layout counts for the controller imported next (and for subprocesses). Returns them."""
    for m in (van_chuyen, sorting):
        if m:
            check(m)
    o = overrides(van_chuyen, sorting)
    os.environ[ENV] = json.dumps(o)
    return o
