import asyncio
import unittest
from types import SimpleNamespace

from pallet_agv import PalletAGV


class PalletAGVTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        clock = SimpleNamespace(time=0.)
        poses = {}

        async def move(targets, duration, **kwargs):
            await asyncio.sleep(0)
            clock.time += duration
            poses.update(targets)

        async def until(t):
            clock.time = t

        self.events = []
        self.k = SimpleNamespace(scheduler=clock, poses=poses,
            LG=SimpleNamespace(floors=lambda: [1, 2, 3, 4], Z05_WORKERS=list(range(4)),
                               z05_jack_home=lambda f, w: (-2.95, 10., (f-1)*4.5, 0.),
                               FF=SimpleNamespace(Z05_FORKLIFT_HOME=(-2.95, 10.)), LEVELS=[0., 4.5, 9., 13.5]),
            engine=SimpleNamespace(move=move, until=until),
            loose_event=lambda state, **kw: self.events.append((state, kw)))
        self.agv = PalletAGV(self.k, 1.5)

    async def test_same_floor_serialized_and_pallet_delivered(self):
        active = 0
        peak = 0

        async def task(y):
            nonlocal active, peak
            active += 1
            peak = max(peak, active)
            await self.agv.transfer(1, (-2.95, 10.), (-2.95, y),
                                    lambda x,y,z: {'pallet': (x,y,z,0)}, 0., .3, False)
            active -= 1

        async def mission(y):
            async with self.agv.locks[1]:
                await self.agv.run(1, task(y))

        await asyncio.gather(mission(12.), mission(14.))
        self.assertEqual(peak, 1)
        self.assertEqual(self.k.poses['pallet'][:3], (-2.95, 14., .3))
        self.assertEqual(len(self.agv.records), 2)
        self.assertFalse(self.agv.locks[2].locked())

    async def test_charging_blocks_task_and_uses_own_charger(self):
        self.agv.work_s[1] = .8 * self.agv.duty_s

        async def work():
            self.assertEqual(self.events[-1][0], 'Z05_FORKLIFT_TASK_START')
            self.assertGreaterEqual(self.k.scheduler.time, 3 * 3600)

        async with self.agv.locks[1]:
            await self.agv.run(1, work())
        self.assertEqual(self.agv.records[0]['kind'], 'charge')
        self.assertEqual(self.agv.records[0]['end_s'] - self.agv.records[0]['start_s'], 10800)
        self.assertEqual(self.agv.work_s[2], 0)


if __name__ == '__main__':
    unittest.main()
