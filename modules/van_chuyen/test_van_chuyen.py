"""Checks of Module 4 - Vận chuyển (run: python3 -m unittest test_van_chuyen -v, from modules/van_chuyen).

controller.py can be imported once per process, so all checks share one short run: a 1-hour shift with the default
load scaled to one hour (445 loose cartons, 40 full + 10 partial warehouse pallets)."""
import re
import unittest
from collections import defaultdict
from pathlib import Path

from run_van_chuyen import ROUTES, TransportModule, load_config, run_module, summarize

SCENARIO = {'days': 1, 'cycle_duration_s': 3600, 'loose_cartons_per_shift': 445, 'outbound_full_per_shift': 40,
            'units_per_carton': 80, 'storage_out_units_per_day': 100000,
            'units_per_pack_carton': 50, 'p1_pack_unit_s': 0.5, 'p1_carton_handle_s': 17.3}
HERE = Path(__file__).resolve().parent


class TransportChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m = TransportModule(load_config(overrides=SCENARIO))
        run_module(cls.m)
        cls.r = summarize(cls.m, 0.0)
        cls.K = cls.m.K

    def test_u1_cartons_flow_in_time_order(self):
        done = [x for x in self.m.u1 if x.get('done_s') is not None]
        self.assertGreater(len(done), 0.9 * len(self.m.u1))
        for x in done:
            self.assertLessEqual(x['t'], x['open_s'])
            self.assertLess(x['open_s'], x['done_s'])

    def test_zone05_cartons_are_conserved(self):
        """Every carton taken off a warehouse pallet is delivered to one U2 station, and U2 never puts away more."""
        ev = defaultdict(list)
        for e in self.K.events:
            ev[e['state']].append(e)
        taken = defaultdict(int)
        for e in ev['Z05_PALLET_UNPACK_START']:
            taken[e['job']] += e['cartons']
        delivered = defaultdict(int)
        for e in ev['Z05_CARTON_DELIVERED_TO_U2']:
            delivered[e['job']] += 1
        for job, n in delivered.items():
            self.assertLessEqual(n, taken[job])
        # the last carton of a pallet emptied in the final 2 minutes may still be on its way to U2 when the run stops
        picked = {e['job'] for e in ev['Z05_PALLET_EMPTY'] + ev['Z05_PALLET_PARTIAL_RETURN']
                  if e['demo_time_s'] < SCENARIO['cycle_duration_s'] - 120}
        for job in picked:
            self.assertEqual(delivered[job], taken[job])
        self.assertLessEqual(self.r['tong']['u2_boc'], self.r['tong']['z05_thung_giao_u2'])

    def test_storage_in_and_out_are_counted_from_rack_missions(self):
        kho = self.r['kho_luu_tru']
        routes = {x['ma']: x['chuyen'] for x in self.r['lo_tuyen']}
        self.assertEqual(sum(kho['ra']['rack']), routes['PK-P1R'])
        self.assertEqual(sum(kho['vao']['rack']), routes['UNP-U1R'] + routes['UNP-U2R'])
        self.assertEqual(sum(kho['ra']['lo']), sum(kho['ra']['rack']) * kho['lo_moi_rack_ra'])

    def test_pack_cartons_take_their_units_from_the_racks(self):
        """Every rack taken away from a desk was emptied by 50-unit cartons (640 units per rack)."""
        per_rack = self.K.P1_PER_RACK * self.m.p['units_per_carton']
        for key, st in self.K.P1_STATE.items():
            started = self.K._P1_DEMAND_COUNT.get(key, 0)
            taken = st['rack_swaps'] * per_rack + (per_rack - st.get('rack_units', per_rack))
            self.assertLessEqual(abs(taken - started * 50), per_rack, key)
        self.assertGreater(sum(st['rack_swaps'] for st in self.K.P1_STATE.values()), 0)

    def test_one_pallet_per_gate(self):
        """A floor gate of an output lift holds one pallet at a time (warehouse pallets and returns together)."""
        spans = defaultdict(list)
        for x in self.m.requests.values():
            if x.get('gate_s') is not None and x.get('cleared_s') is not None:
                spans[(x['port'], x['floor'])].append((x['gate_s'], x['cleared_s']))
        for x in self.m.returns.values():
            if x.get('gate_free_s') is not None and x.get('handed_s') is not None:
                spans[(x['port'], x['floor'])].append((x['gate_free_s'], x['handed_s']))
        self.assertTrue(spans)
        for key, sp in spans.items():
            sp.sort()
            for (a0, a1), (b0, b1) in zip(sp, sp[1:]):
                self.assertLessEqual(a1, b0 + 1e-6, key)

    def test_every_agv_mission_is_a_route(self):
        codes = {re.match(r'([A-Z0-9]+-[A-Z0-9]+)-', t['task_code']).group(1) for t in self.K.tracker.agv_tasks}
        self.assertTrue(codes)
        self.assertTrue(codes <= set(ROUTES), codes - set(ROUTES))
        self.assertTrue(all(x['chuyen'] > 0 for x in self.r['lo_tuyen'] if x['ma'] in ('UNP-U2R', 'PK-P1R', 'PK-P1T')))

    def test_three_states_add_up(self):
        for a in self.r['agv']:
            self.assertAlmostEqual(a['lam_viec'] + a['cho'] + a['ranh'], 100.0, delta=0.2)
        for rows in self.r['cong_nhan'].values():
            for w in rows:
                self.assertAlmostEqual(w['lam_viec'] + w['cho'] + w['ranh'], 100.0, delta=0.2)

    def test_scene_is_a_verbatim_subset_of_the_full_scene(self):
        """The 3D scene of the module reuses the full model's models unchanged (same poses), for later integration."""
        scene = HERE / 'van_chuyen.sdf'
        full = HERE.parents[1] / 'warehouse.sdf'
        if not scene.exists() or not full.exists():
            self.skipTest('van_chuyen.sdf / warehouse.sdf not built')
        pat = r'(<model name="([^"]+)">.*?</model>)'
        whole = {n: m for m, n in re.findall(pat, full.read_text(encoding='utf-8'), flags=re.S)}
        own = re.findall(pat, scene.read_text(encoding='utf-8'), flags=re.S)
        self.assertGreater(len(own), 1000)
        for m, n in own:
            if n != 'm4_ground':
                self.assertEqual(m, whole.get(n), n)


if __name__ == '__main__':
    unittest.main()
