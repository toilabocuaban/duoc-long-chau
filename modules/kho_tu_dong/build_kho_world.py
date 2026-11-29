"""3D scene of Module 2 only: the 9-level automated store (racks, rails, shuttles, shuttle lift, chargers), the input /
output lifts with their chain conveyors, level buffers and floor gates, the two manual forklifts, the warehouse pallets
and the first `view_stock_models` pallets of the initial stock at their rack slots (they leave first: FIFO).
Models are copied verbatim from warehouse.sdf (see modules/view_common.py); the stock pallets reuse the pallet model
of the full scene at the cells controller.initial_stock_cell gives. Writes modules/kho_tu_dong/kho_tu_dong.sdf.

  python3 build_kho_world.py
"""
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(HERE.parent))
import view_common as VC  # noqa: E402

SDF_PATH = HERE / 'kho_tu_dong.sdf'
KEEP = re.compile(r'(site|cad_rack_structure|cad_running_rails|cad_dock_apron|shared_maintenance_grating'
                  r'|(in|out)_(tower|lift|counterweight)_\d+|chain_in_\d+|(in|out)_buffer_\d+_\d+|out_(link|corner|gate)_\d+_\d+'
                  r'|shuttle_\d+|shuttle_deck_\d+|shuttle_wheels_[xy]_\d+|shuttle_lift_(tower|cabin|cw)|shuttle_chargers_\d+'
                  r'|agv_\d+|fork_\d+|pallet_\d+|pallet_pool_\d+|z05_ret_deck_\d+)')


def build():
    cfg = json.loads((HERE / 'kho_config.json').read_text(encoding='utf-8'))
    n_stock = min(int(cfg['initial_stock_pallets']), int(cfg.get('view_stock_models', 450)))
    n_ctn = int(cfg.get('view_z05_cartons', 60))
    scene = VC.models(VC.full_scene())
    kept = []
    template = None
    for xml, name in scene:
        m = re.fullmatch(r'z05_carton_\d+_(\d+)', name)
        if KEEP.fullmatch(name) or (m and int(m.group(1)) < n_ctn):
            kept.append(xml)
        if name == 'pallet_pool_0':
            template = xml
    from cad_navigation import LAYOUT, initial_stock_cell
    C = json.loads((ROOT / 'config.json').read_text())
    for i in range(n_stock):   # names as in run_kho.WarehouseModule.setup
        sid, level = initial_stock_cell(i)
        kept.append(VC.model_with(template, f'kho_stock_{i}', LAYOUT.slot_point(sid) + (C['storage_levels'][level], 0)))
    # Camera south of the store, looking north over the inbound buffer, forklifts and lifts into the racks.
    return VC.write_world(SDF_PATH, 'Module 2 - Kho tu dong', (22, -20, 24, 0, .62, 1.5708), kept)


if __name__ == '__main__':
    print(f'Generated {SDF_PATH.name}: {build()} models')
