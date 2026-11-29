"""Shared helpers of Module 1 - Docking: paths and the merged configuration."""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import truck_plan as TP  # noqa: E402

DEFAULT_CONFIG = HERE / 'docking_config.json'
SDF_PATH = HERE / 'docking.sdf'
WORLD = 'docking'
MAX_BUFFERS = 8   # buffer positions available in the CAD layout (config.json)


def load_config(path=DEFAULT_CONFIG, overrides=None):
    """config.json overlaid with the module parameters. Returns (merged config, module parameters)."""
    base = json.loads((ROOT / 'config.json').read_text(encoding='utf-8'))
    module = {k: v for k, v in json.loads(Path(path).read_text(encoding='utf-8')).items() if not k.startswith('_')}
    module.update(overrides or {})
    c = {**base, **module}
    shift = float(c['cycle_duration_s'])
    trucks = int(c['inbound_trucks_per_day'])
    if shift <= 0 or trucks <= 0:
        raise ValueError('cycle_duration_s and inbound_trucks_per_day must be > 0')
    if not c.get('inbound_truck_interval_s'):
        # even arrivals over [0, shift - last_order_before_end_s] so the last trucks can still be finished within the shift
        c['inbound_truck_interval_s'] = (shift - float(c.get('last_order_before_end_s') or 0)) / trucks
    module['inbound_truck_interval_s'] = c['inbound_truck_interval_s']
    for key, slots in (('even_buffer_count', 'inbound_pickup_slots'), ('odd_buffer_count', 'loose_pallet_spots')):
        n = int(c[key])
        if not 1 <= n <= min(MAX_BUFFERS, len(base[slots])):
            raise ValueError(f'{key} must be 1..{min(MAX_BUFFERS, len(base[slots]))}')
        c[slots] = base[slots][:n]
    if not 1 <= int(c['dock_active_count']) <= 11:
        raise ValueError('dock_active_count must be 1..11')
    if int(c['dock_worker_pool']) < 1:
        raise ValueError('dock_worker_pool must be >= 1')
    c['truck_mode'] = True
    c['truck_count_visible'] = int(c['dock_active_count'])
    c['dock_max_cartons_per_pallet'] = max(int(base.get('dock_max_cartons_per_pallet', 0)), TP.max_cartons_per_pallet(c))
    return c, module
