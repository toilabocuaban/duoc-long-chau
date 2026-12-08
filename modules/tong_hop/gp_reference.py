"""GP equipment limits and the evaluation scenario confirmed by the user.

This validates configuration, not process compliance or throughput.
"""
import copy
import math


REFERENCE = {
    'proposal': 'KTCN.GP.2026.1974 v2.0',
    'confirmed_on': '2026-12-01',
    'warehouse_capacity': 10368,
    'picking_stations_per_floor': 30,   # 14 CAD + 16 assumed (second row, four_floor_scene._extra_stations)
    'picking_floors': 4,
    'proposal_picking_stations_per_floor': 30,
    'target_units_per_day': 800000,
    'confirmed_assumptions': {
        'units_per_carton': 80,
        'units_per_pack_carton': 50,
        'u1_open_carton_s': 1.2,
        'u2_open_carton_s': 1.2,
        'u1_pick_box_s': 1.5,
        'u2_pick_box_s': 1.5,
        'p1_pack_unit_s': 0.5,
        'p1_carton_handle_s': 17.3,
    },
    'partial_pallet_return_gate': 'same_floor_shared_gate',
    'unpack_forklifts_per_floor': 1,
    'unpack_chargers_per_floor': 1,
    'pending_process_decisions': [],
}


def validate(cfg, modules):
    """Reject runs outside GP limits or the confirmed evaluation scenario."""
    errors = []

    def number(value, label, low, high):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            errors.append(f'{label}: cần giá trị số hữu hạn')
        elif not low <= value <= high:
            errors.append(f'{label} = {value}: phải trong [{low}, {high}]')

    number(cfg.get('suc_chua_kho_pallet'), 'suc_chua_kho_pallet', 10368, 10368)
    for key in ('unpack_forklifts_per_floor', 'unpack_chargers_per_floor'):
        number(cfg.get(key), key, 1, 1)
    number(cfg.get('unpack_forklift_speed_mps'), 'unpack_forklift_speed_mps', 1e-12, 1.5)
    number(cfg.get('unpack_forklift_duty_hours'), 'unpack_forklift_duty_hours', 6, 8)
    number(cfg.get('unpack_forklift_charge_hours'), 'unpack_forklift_charge_hours', 2, 3)
    if cfg.get('partial_pallet_return_gate') != REFERENCE['partial_pallet_return_gate']:
        errors.append('partial_pallet_return_gate: phải hoàn qua cửa giao nhận cùng tầng xuất')
    for module in ('docking', 'kho', 'sorting', 'van_chuyen'):
        number(modules[module].get('cycle_duration_s'), f'{module}.cycle_duration_s', 28800, 28800)
    number(modules['sorting'].get('carton_conveyor_speed'), 'sorting.carton_conveyor_speed', .5, 1.)
    number(modules['sorting'].get('diverter_speed_mps'), 'sorting.diverter_speed_mps', 1e-12, 1.)
    number(modules['sorting'].get('diverter_raise_s'), 'sorting.diverter_raise_s', 5., 5.)  # GP value corrected by the user: 5 s
    number(modules['sorting'].get('diverter_lower_s'), 'sorting.diverter_lower_s', 0., math.inf)
    kh = modules['kho']
    for key, maximum in (('shuttle_speed', 1.5), ('lift_speed', 1.), ('conveyor_speed', 16 / 60)):
        number(kh.get(key), f'kho.{key}', 1e-12, maximum)
    number(kh.get('shuttle_acceleration'), 'kho.shuttle_acceleration', .3, math.inf)
    vc = modules['van_chuyen']
    for key in ('u1_agv_speed', 'u2_agv_speed', 'p1_agv_speed'):
        number(vc.get(key), f'van_chuyen.{key}', 1e-12, 2.)
    number(vc.get('storage_out_units_per_day'), 'van_chuyen.storage_out_units_per_day', 800000, 800000)
    for key, value in REFERENCE['confirmed_assumptions'].items():
        number(vc.get(key), f'van_chuyen.{key}', value, value)
    if errors:
        raise ValueError('Cấu hình chưa phù hợp GP/phương án đã chốt:\n- ' + '\n- '.join(errors))


def snapshot(stations_per_floor, floors):
    if stations_per_floor not in (10, REFERENCE['picking_stations_per_floor']) or floors != 4:
        raise ValueError(f"Phương án đã chốt cần {REFERENCE['picking_stations_per_floor']} trạm picking/tầng trên 4 tầng")
    result = copy.deepcopy(REFERENCE)
    result['picking_stations_per_floor'] = stations_per_floor
    return result
