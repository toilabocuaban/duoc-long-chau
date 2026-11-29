"""Checks of Module 2 - Kho tự động (run: python3 -m unittest test_kho -v, from modules/kho_tu_dong).

controller.py can be imported once per process, so all checks share one short run: a 1-hour shift with the
default load scaled to one hour (35 inbound, 46 outbound orders, 5 odd returns)."""
import unittest

from run_kho import INITIAL_JOB_BASE, WarehouseModule, load_config, run_module, summarize

SCENARIO = {'days': 1, 'cycle_duration_s': 3600, 'inbound_pallets_per_shift': 35, 'outbound_full_per_shift': 37,
            'odd_return_pallets_per_shift': 5, 'partial_return_after_s': 300}


class WarehouseChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m = WarehouseModule(load_config(overrides=SCENARIO))
        run_module(cls.m)
        cls.r = summarize(cls.m, 0.0)
        cls.K = cls.m.K

    def test_inbound_flow_and_time_order(self):
        stored = [x for x in self.m.inbound if x.get('stored_s') is not None]
        self.assertGreaterEqual(len(stored), SCENARIO['inbound_pallets_per_shift'] - 3)
        for x in stored:
            self.assertLessEqual(x['arrival_s'], x['placed_s'] + 1e-6)
            self.assertLessEqual(x['placed_s'], x['picked_s'])
            self.assertLess(x['picked_s'], x['stored_s'])

    def test_counts_match_equipment_records(self):
        """Module counts (from events) agree with the factory model's own lift records."""
        lifted_in = sum(lf['inbound_count'] for lid, lf in self.K.tracker.lifts.items() if lid.startswith('in_'))
        self.assertLessEqual(self.r['tong']['nhap_cat'], lifted_in)
        self.assertGreaterEqual(self.r['tong']['nhap_cat'], lifted_in - 2)

    def test_outbound_first_in_first_out(self):
        jobs = [x['job'] for x in self.r['xuat'] if 'job' in x]
        self.assertTrue(jobs)
        stock = sorted(j for j in jobs if j >= INITIAL_JOB_BASE)
        self.assertEqual(stock, list(range(INITIAL_JOB_BASE, INITIAL_JOB_BASE + len(stock))))

    def test_partial_orders_come_back(self):
        partial = [x for x in self.r['xuat'] if x['partial'] and x.get('gate_s') is not None]
        self.assertTrue(partial)
        returned = {j for j, v in self.m.returns.items() if v['type'] == 'partial'}
        early = [x for x in partial if x['gate_s'] + SCENARIO['partial_return_after_s'] + 600 < 3600]
        self.assertTrue(all(x['job'] in returned for x in early))
        stored_back = [v for v in self.m.returns.values() if v.get('stored_s') is not None]
        self.assertTrue(stored_back)

    def test_limits_and_no_faults(self):
        self.assertLessEqual(self.r['buffer']['max'], len(self.K.INBOUND_PICKUP_SLOTS))
        self.assertEqual(sum(self.r['loi'].values()), 0)
        for group in (self.r['shuttle'], self.r['thang'], self.r['xe_nang']):
            for x in group:
                self.assertAlmostEqual(x['lam_viec'] + x['cho'] + x['ranh'], 100.0, delta=0.1)


if __name__ == '__main__':
    unittest.main()
