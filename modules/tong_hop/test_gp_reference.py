import copy
import unittest

import gp_reference
from run_tong_hop import HERE, load_inputs, read_json


class GPReferenceTests(unittest.TestCase):
    def setUp(self):
        self.cfg = read_json(HERE / 'tong_hop_config.json')
        self.mods, _, _ = load_inputs()

    def test_current_configuration(self):
        gp_reference.validate(self.cfg, self.mods)
        self.assertEqual(gp_reference.snapshot(30, 4)['target_units_per_day'], 800000)

    def test_reject_equipment_limits_and_nonfinite_values(self):
        for module, key, value in (
            ('sorting', 'carton_conveyor_speed', 2),
            ('sorting', 'carton_conveyor_speed', float('nan')),
            ('kho', 'conveyor_speed', .27),
            ('kho', 'shuttle_speed', 1.6),
            ('van_chuyen', 'p1_agv_speed', 2.1),
        ):
            with self.subTest(module=module, key=key, value=value):
                mods = copy.deepcopy(self.mods)
                mods[module][key] = value
                with self.assertRaises(ValueError):
                    gp_reference.validate(self.cfg, mods)

    def test_reject_changed_capacity_or_reduced_target(self):
        self.cfg['suc_chua_kho_pallet'] = 10000
        with self.assertRaises(ValueError):
            gp_reference.validate(self.cfg, self.mods)
        self.cfg['suc_chua_kho_pallet'] = 10368
        self.mods['van_chuyen']['storage_out_units_per_day'] = 400000
        with self.assertRaises(ValueError):
            gp_reference.validate(self.cfg, self.mods)

    def test_layout_and_snapshot_isolation(self):
        with self.assertRaises(ValueError):
            gp_reference.snapshot(14, 4)
        snapshot = gp_reference.snapshot(30, 4)
        snapshot['confirmed_assumptions']['units_per_carton'] = 1
        self.assertEqual(gp_reference.snapshot(30, 4)['confirmed_assumptions']['units_per_carton'], 80)

    def test_return_gate_decision(self):
        self.assertEqual(gp_reference.snapshot(30, 4)['partial_pallet_return_gate'], 'same_floor_shared_gate')
        self.cfg['partial_pallet_return_gate'] = 'ground_floor_inbound'
        with self.assertRaises(ValueError):
            gp_reference.validate(self.cfg, self.mods)


if __name__ == '__main__':
    unittest.main()
