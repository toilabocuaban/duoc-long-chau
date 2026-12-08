"""Snapshot model geometry and configured equipment ratings for reproducible reports."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def load():
    return json.loads((ROOT / 'equipment_specs.json').read_text(encoding='utf-8'))


def validate(specs, base_config):
    if specs['rack']['rated_payload_kg'] > specs['latent_agv']['rated_payload_kg']:
        raise ValueError('Tải trọng rack vượt khả năng AGV nâng rack')
    if base_config['carton_specs']['max_weight_kg'] > specs['diverter']['rated_payload_kg']:
        raise ValueError('Khối lượng thùng cấu hình vượt tải trọng hệ chuyển hướng')
    trolley = specs['trolley']
    for key, cfg_key in (('carton_capacity', 'trolley_capacity'), ('finished_carton_capacity', 'finished_trolley_capacity')):
        if key in trolley and cfg_key in base_config and int(trolley[key]) != int(base_config[cfg_key]):
            raise ValueError(f'Sức chứa trolley trong equipment_specs.json ({key}={trolley[key]}) '
                             f'khác config.json ({cfg_key}={base_config[cfg_key]})')
    if specs['storage']['low_slots'] + specs['storage']['high_slots'] != 10368:
        raise ValueError('Tổng số vị trí kho không bằng 10.368')
