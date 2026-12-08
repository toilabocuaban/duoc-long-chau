import ast
import asyncio
from pathlib import Path
from types import SimpleNamespace
import unittest


class DiverterTests(unittest.IsolatedAsyncioTestCase):
    async def test_route_has_distinct_belt_transfer_and_raise_lower_times(self):
        # Execute the actual controller function with a deterministic clock, without starting the factory.
        root=Path(__file__).resolve().parents[2]
        tree=ast.parse((root/'controller.py').read_text(encoding='utf8'))
        fn=next(x for x in tree.body if isinstance(x,ast.AsyncFunctionDef) and x.name=='sorting_carton_route')
        clock=SimpleNamespace(time=0.)
        legs=[]
        events=[]
        async def until(t): clock.time=t
        async def follow(name,points,speed):
            legs.append((points,speed))
            clock.time += 10/speed
        ns={'C':{'carton_conveyor_speed':.5,'diverter_speed_mps':1.,'diverter_raise_s':.3,'diverter_lower_s':.3},
            '_DIVERTER_LOCKS':{},'asyncio':asyncio,'scheduler':clock,
            'engine':SimpleNamespace(until=until),'follow_path':follow,
            'loose_event':lambda state,**kw:events.append((state,clock.time))}
        exec(compile(ast.Module(body=[fn],type_ignores=[]),'controller.py','exec'),ns)
        points=[(0,0,0),(1,0,0),(2,0,0),(2,1,0),(2,2,0)]
        await ns['sorting_carton_route']('carton',1,0,points)
        self.assertEqual([x[1] for x in legs],[.5,1.,.5])
        self.assertAlmostEqual(clock.time,50.6)
        self.assertEqual(legs[0][0][-1],legs[1][0][0])
        self.assertEqual(legs[1][0][-1],legs[2][0][0])
        self.assertEqual([x[0] for x in events],['DIVERTER_CYCLE_START','DIVERTER_CYCLE_END'])
        self.assertFalse(ns['_DIVERTER_LOCKS'][(1,0)].locked())


if __name__=='__main__': unittest.main()
