import asyncio
import unittest

from run_tong_hop import load_inputs
from fefo_inventory import FEFOInventory
from conveyor_usage import occupied_seconds
import truck_plan


class GPCommentsTests(unittest.IsolatedAsyncioTestCase):
    def test_truck_pallet_conservation(self):
        _,_,cfg=load_inputs()
        plan=truck_plan.build_day_plan(cfg)
        self.assertEqual(len(plan),60)
        self.assertEqual(sum(t['cartons'] for t in plan),12000)
        self.assertEqual({t['cartons'] for t in plan},{180,210})
        pallets=[p for t in plan for p in t['pallets']]
        self.assertEqual({p['cartons'] for p in pallets},{30})
        self.assertEqual(sum(p['cartons'] for p in pallets if p['odd_type']=='lt10'),3600)

    async def test_fefo_and_partial_return_preserve_lot(self):
        clock=[0.]
        q=FEFOInventory(lambda:clock[0],28800)
        q.metadata.update({'late':{'lot':'late','receipt_day':-5,'expiry_day':60},
                           'soon':{'lot':'soon','receipt_day':-1,'expiry_day':20}})
        late=(1,0,'s1',0,'late'); soon=(2,1,'s2',1,'soon')
        await q.put(late);await q.put(soon)
        self.assertEqual(await q.get(),soon)
        clock[0]=100
        await q.put(soon)
        self.assertEqual(await q.get(),soon)
        self.assertEqual(q.metadata['soon']['receipt_day'],-1)
        self.assertEqual(q.metadata['soon']['expiry_day'],20)
        self.assertEqual(await q.get(),late)

    def test_belt_occupancy_is_union_not_sum(self):
        self.assertEqual(occupied_seconds([(0,10),(5,15),(20,30)],25),20)

    async def test_reused_physical_pallet_gets_new_lot(self):
        clock=[0.]
        q=FEFOInventory(lambda:clock[0],28800)
        await q.put((1,0,'s1',0,'pallet_even_0'))
        await q.get()
        first=q.metadata['pallet_even_0']['lot']
        clock[0]=123
        await q.put((2,0,'s2',0,'pallet_even_0'))
        self.assertNotEqual(first,q.metadata['pallet_even_0']['lot'])
        self.assertEqual(q.metadata['pallet_even_0']['receipt_day'],123/28800)
        self.assertEqual(len(q.lot_history),2)


if __name__=='__main__':unittest.main()
