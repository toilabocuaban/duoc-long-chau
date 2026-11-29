"""Checks of Module 3 - Sorting (run: python3 -m unittest test_sorting -v, from modules/sorting).

controller.py can be imported once per process, so all checks share one short run: a 1-hour shift with
15 loose pallets (the plan scaled to one hour)."""
import unittest

from run_sorting import SortingModule, load_config, run_module, summarize

SCENARIO = {'days': 1, 'cycle_duration_s': 3600, 'odd_pallets_per_shift': 15}


class SortingChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m = SortingModule(load_config(overrides=SCENARIO))
        run_module(cls.m)
        cls.r = summarize(cls.m, 0.0)
        cls.K = cls.m.K

    def test_every_carton_of_every_pallet_reaches_a_floor(self):
        cartons = sum(x['cartons'] for x in self.m.pallets)
        self.assertEqual(self.r['tong']['pallet_het'], SCENARIO['odd_pallets_per_shift'])
        self.assertEqual(len(self.m.trips), cartons)
        self.assertEqual(self.r['tong']['thung_len_bang'], cartons)

    def test_time_order(self):
        for x in self.m.pallets:
            self.assertLessEqual(x['arrival_s'], x['placed_s'])
            self.assertLess(x['placed_s'], x['empty_s'])
        for t in self.m.trips:
            p = self.m.pallets[t['pallet']]
            self.assertLessEqual(p['placed_s'], t['belt_s'])
            self.assertLess(t['belt_s'], t['merge_s'] + 1e-6)
            self.assertLess(t['merge_s'], t['arrive_s'])

    def test_round_robin_floors_and_return_ratio(self):
        per_floor = [f['thung'] for f in self.r['theo_tang']]
        self.assertLessEqual(max(per_floor) - min(per_floor), 1)
        ratio = self.m.p['odd_return_ratio']
        for f in self.r['theo_tang']:      # 30% of each floor's cartons (counted per branch: at most 1 short per branch)
            self.assertLessEqual(f['hoan'], f['thung'] * ratio + 1e-9)
            self.assertGreaterEqual(f['hoan'], f['thung'] * ratio - len(self.K.LG.BRANCHES))
        for b in self.r['theo_nhanh']:
            self.assertEqual(b['hoan'], int(b['thung'] * ratio + 1e-9))
        self.assertEqual(sum(self.K.ODD_RETURN_PENDING.values()), self.r['tong']['thung_hoan'])

    def test_route_ends_at_the_branch_head_of_the_full_model(self):
        """The carton route is the factory model's own: it ends at the north end of the floor's sorting branch."""
        LG = self.K.LG
        for f in LG.floors():
            for b, rect in enumerate(LG.BRANCHES):
                end = LG.route(f, LG.U758[0] + .5, b)[-1]
                self.assertAlmostEqual(end[0], LG.FF.cx(rect), places=6)
                self.assertAlmostEqual(end[1], rect[3] - .3, places=6)
                self.assertAlmostEqual(end[2], LG.zc(f), places=6)

    def test_limits(self):
        self.assertLessEqual(self.r['vi_tri']['max'], int(self.m.p['spot_count']))
        for o in self.r['cong_nhan']:
            self.assertGreater(o['thung'], 0)
            self.assertLessEqual(o['lam_viec'], 100.0 + 1e-6)
        self.assertEqual(sum(o['thung'] for o in self.r['cong_nhan']), self.r['tong']['thung_len_bang'])


if __name__ == '__main__':
    unittest.main()
