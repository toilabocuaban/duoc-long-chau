"""Checks of Module 1 - Docking (run: python3 -m unittest test_docking -v, from modules/docking)."""
import asyncio
import unittest

from docking_common import load_config
from run_docking import DockingModule, SimEngine, summarize


def run(**overrides):
    c, params = load_config(overrides={'days': 1, **overrides})
    m = DockingModule(c)
    asyncio.run(m.run())
    return m, summarize(m, params, 0.0)


class EngineChecks(unittest.TestCase):
    def test_events_fire_in_time_order(self):
        order = []

        async def main():
            eng = SimEngine({})

            async def wake(t, tag):
                await eng.until(t)
                order.append((round(eng.time, 6), tag))
            tasks = [asyncio.create_task(wake(t, tag)) for t, tag in ((5, 'b'), (1, 'a'), (5, 'c'), (9, 'd'))]
            await eng.run(lambda: all(t.done() for t in tasks))
        asyncio.run(main())
        self.assertEqual(order, [(1, 'a'), (5, 'b'), (5, 'c'), (9, 'd')])


class DockingChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m, cls.r = run()

    def test_whole_day_plan_is_unloaded(self):
        c = self.m.c
        self.assertEqual(len(self.m.trucks), c['inbound_trucks_per_day'])
        self.assertTrue(all('departed_s' in t and 'done_s' in t for t in self.m.trucks.values()))
        delivered = [p for p in self.m.pallets if 'delivered_s' in p]
        self.assertEqual(sum(p['cartons'] for p in delivered), c['inbound_trucks_per_day'] * c['inbound_cartons_per_truck'])
        # Default routing: even and odd >10 cartons/SKU to the warehouse buffer, odd <10 to the sorting conveyor.
        self.assertEqual(sum(p['kind'] == 'even' for p in delivered),
                         c['warehouse_inbound_target'] + c['warehouse_inbound_odd_gt10_target'])
        self.assertEqual(sum(p['kind'] == 'odd' for p in delivered), c['warehouse_inbound_odd_lt10_target'])
        self.assertTrue(all(p['kind'] == 'even' for p in delivered if p['loai'] == 'le_gt10'))

    def test_fulfilment_never_above_plan(self):
        from report_docking import evaluate
        rows, _ = evaluate(self.r)
        self.assertTrue(all(e['dap_ung'] is None or e['dap_ung'] <= 1.0 for e in rows))

    def test_arrivals_are_even_over_the_shift(self):
        arrivals = sorted(t['arrival_s'] for t in self.m.trucks.values())
        gaps = {round(b - a, 6) for a, b in zip(arrivals, arrivals[1:])}
        window = self.m.c['cycle_duration_s'] - float(self.m.c.get('last_order_before_end_s') or 0)
        self.assertEqual({round(g, 3) for g in gaps}, {round(window / self.m.c['inbound_trucks_per_day'], 3)})

    def test_time_order_of_every_truck(self):
        for t in self.m.trucks.values():
            self.assertLessEqual(t['arrival_s'], t['docked_s'])
            self.assertLessEqual(t['docked_s'], t['crew_s'])
            self.assertLessEqual(t['crew_s'], t['departed_s'])
            self.assertLessEqual(t['departed_s'], t['done_s'])

    def test_buffer_never_overfilled(self):
        self.assertLessEqual(self.m.g_buf['even'].max, len(self.m.buffers.slots['even']))
        self.assertLessEqual(self.m.g_buf['odd'].max, len(self.m.buffers.slots['odd']))
        self.assertLessEqual(self.m.g_crew.max, self.m.flow.pool_size)

    def test_same_seed_same_result(self):
        _, again = run()
        self.assertAlmostEqual(again['ket_thuc_s'], self.r['ket_thuc_s'], places=6)


class DownstreamChecks(unittest.TestCase):
    def test_slow_downstream_blocks_the_dock(self):
        """One even buffer held 30 min by Module 2: even pallets queue at the dock and workers wait."""
        m, r = run(even_buffer_count=1, even_buffer_hold_s=1800)
        self.assertGreater(r['cn_cho_pct'], 1.0)
        self.assertTrue(any(w['kind'] == 'DOCK_SLOT_WAIT' for w in m.waits))
        even = sorted(p['delivered_s'] for p in m.pallets if p['kind'] == 'even')
        self.assertTrue(all(b - a >= 1800 - 1e-6 for a, b in zip(even, even[1:])))

    def test_gt10_can_still_go_to_sorting(self):
        m, _ = run(odd_gt10_destination='sorting')
        self.assertTrue(all(p['kind'] == 'odd' for p in m.pallets if p['loai'] == 'le_gt10'))

    def test_fewer_workers_take_longer(self):
        _, base = run()
        _, short = run(dock_worker_pool=4)
        self.assertGreater(short['giai_phong_xe_phut']['tb'], base['giai_phong_xe_phut']['tb'])


if __name__ == '__main__':
    unittest.main()
