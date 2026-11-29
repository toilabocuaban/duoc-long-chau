"""Module 1 - Docking, run on its own.

Trucks arrive evenly over the shift, the shared dock crew unloads them carton by carton (dock_flow.DockFlow, the
same process code as the full factory model) and pulls every finished pallet to its buffer:
  even pallet -> automated-warehouse inbound buffer (handed to Module 2)
  odd pallet  -> sorting conveyor feed spot          (handed to Module 3)
Downstream modules are replaced by a configurable hold time per buffer (see QUY_TAC_DOCKING.md).

  python3 run_docking.py                 fast run without 3D, writes the Excel report
  python3 run_docking.py --view          animate the dock area only in Gazebo (docking.sdf)
"""
import argparse
import asyncio
import heapq
import json
import math
import random
import sys
import time
from collections import defaultdict
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path

from docking_common import ROOT, WORLD, load_config, DEFAULT_CONFIG

import dock_flow as DF          # noqa: E402  (path set up by docking_common)
import loose_goods as LG        # noqa: E402
import truck_plan as TP         # noqa: E402
import truck_scene as TS        # noqa: E402
from motion_profile import blend                      # noqa: E402
from sdf_parts import HIDDEN_Z, HIDDEN_BELOW          # noqa: E402

HOUR = 3600.0


# ------------------------------------------------------------------------------------------------ time integrals
class Gauge:
    """Time integral of a piecewise-constant quantity (value sampled at the start of every interval)."""
    def __init__(self, fn):
        self.fn = fn
        self.total = 0.0
        self.by_hour = defaultdict(float)
        self.max = 0.0

    def accumulate(self, t0, t1):
        v = self.fn()
        self.max = max(self.max, v)
        if v == 0 or t1 <= t0:
            return
        self.total += v * (t1 - t0)
        add_interval(self.by_hour, t0, t1, v)


def add_interval(by_hour, t0, t1, weight=1.0):
    """Add weight * seconds of [t0, t1] to the hour buckets it overlaps."""
    t = t0
    while t < t1 - 1e-9:
        h = int(t // HOUR)
        end = min(t1, (h + 1) * HOUR)
        by_hour[h] += weight * (end - t)
        t = end


# ------------------------------------------------------------------------------------------------ simulation clock
class SimEngine:
    """Simulated clock with the interface DockFlow expects (move / until).

    Fast mode jumps from one scheduled event to the next. View mode advances the clock in 20 frames per wall
    second (times view_speed_multiplier) and sends the interpolated poses of running motions to Gazebo."""
    def __init__(self, poses, view=False, speed=1.0, transmit=None):
        self.time = 0.0
        self.poses = poses
        self.view = view
        self.speed = speed
        self.transmit = transmit
        self.gauges = []
        self._heap = []
        self._seq = 0
        self.active = {}          # id(item) -> item, view mode only
        self.pending = {}         # poses waiting to be sent to Gazebo

    def _push(self, when, item):
        fut = asyncio.get_running_loop().create_future()
        self._seq += 1
        heapq.heappush(self._heap, (when, self._seq, fut, item))
        return fut

    async def until(self, when):
        if when <= self.time + 1e-9:
            return
        await self._push(when, None)

    async def move(self, targets, speed=2, duration=None, kind=None, transform=None, shape=None, exact=False):
        dur = max(0.0, float(duration or 0.0))
        item = {'targets': {n: tuple(v) for n, v in targets.items()}, 'transform': transform,
                't0': self.time, 'dur': dur}
        if self.view:
            item['starts'] = {n: self.poses.get(n, v) for n, v in item['targets'].items()}
            self.active[id(item)] = item
        await self._push(self.time + dur, item)

    def _finish(self, item):
        final = item['transform'](1.0) if item['transform'] else item['targets']
        self.poses.update(final)
        if self.view:
            self.active.pop(id(item), None)
            self.pending.update(final)

    def _advance(self, t):
        if t > self.time:
            for g in self.gauges:
                g.accumulate(self.time, t)
            self.time = t

    def _pop_due(self, until_t):
        while self._heap and self._heap[0][0] <= until_t + 1e-9:
            _, _, fut, item = heapq.heappop(self._heap)
            if item is not None:
                self._finish(item)
            if not fut.done():
                fut.set_result(None)

    @staticmethod
    async def _drain():
        """Let every runnable task run until all of them wait on the clock again."""
        loop = asyncio.get_running_loop()
        for _ in range(1_000_000):
            await asyncio.sleep(0)
            if not loop._ready:   # CPython event-loop ready queue
                return
        raise RuntimeError('Event loop never became idle')

    async def run(self, finished):
        if self.view:
            return await self._run_view(finished)
        while True:
            await self._drain()
            if finished():
                return
            if not self._heap:
                raise RuntimeError('Mô phỏng bị kẹt: không còn sự kiện nào nhưng chưa xử lý hết xe')
            when = self._heap[0][0]
            self._advance(when)
            self._pop_due(when)

    async def _run_view(self, finished):
        frame = 1.0 / 20.0
        frames = 0
        next_wall = time.perf_counter()
        while True:
            await self._drain()
            if finished():
                return
            target = self.time + frame * self.speed
            while self._heap and self._heap[0][0] <= target:
                when = self._heap[0][0]
                self._advance(when)
                self._pop_due(when)
                await self._drain()
            self._advance(target)
            for item in list(self.active.values()):
                q = blend(min(1.0, (self.time - item['t0']) / item['dur'])) if item['dur'] > 0 else 1.0
                if item['transform']:
                    self.pending.update(item['transform'](q))
                else:
                    self.pending.update({n: tuple(a + (b - a) * q for a, b in zip(item['starts'][n], v))
                                         for n, v in item['targets'].items()})
            frames += 1
            if self.transmit and frames % 100 == 1:
                # Full resync every 5 wall seconds: the GUI misses updates sent before it subscribed, and objects
                # that move only once (trucks, buffer pallets) would otherwise keep a stale pose on screen.
                self.pending, batch = {}, {**self.poses, **self.pending}
                self.transmit(batch, force=True)
            elif self.pending and self.transmit:
                batch, self.pending = self.pending, {}
                self.transmit(batch)
            next_wall += frame
            delay = next_wall - time.perf_counter()
            if delay > 0:
                await asyncio.sleep(delay)
            else:
                next_wall = time.perf_counter()


# ------------------------------------------------------------------------------------------------ Gazebo link
class GazeboLink:
    def __init__(self, world=WORLD):
        from gz.transport13 import Node
        from gz.msgs10.pose_v_pb2 import Pose_V
        from gz.msgs10.boolean_pb2 import Boolean
        self.node, self.Pose_V, self.Boolean = Node(), Pose_V, Boolean
        self.service = f'/world/{world}/set_pose_vector'
        self.sent = {}
        self.camera_retries = 3

    def wait_ready(self, timeout_s=900):
        t0 = time.monotonic()
        while time.monotonic() - t0 < timeout_s:
            services = self.node.service_list()
            if self.service in services and '/gui/move_to/pose' in services:
                print(f'Cửa sổ 3D đã sẵn sàng sau {time.monotonic() - t0:.0f} giây.', flush=True)
                return
            time.sleep(1)
        raise SystemExit('Gazebo chưa sẵn sàng. Xem docking-gazebo.log.')

    def set_camera(self, eye, target):
        """Same camera call as view.py of the factory model."""
        from gz.msgs10.gui_camera_pb2 import GUICamera
        x, y, z = eye
        yaw = math.atan2(target[1] - y, target[0] - x)
        pitch = math.atan2(z - target[2], math.hypot(target[0] - x, target[1] - y))
        m = GUICamera()
        m.pose.position.x, m.pose.position.y, m.pose.position.z = x, y, z
        m.pose.orientation.w = math.cos(yaw / 2) * math.cos(pitch / 2)
        m.pose.orientation.x = -math.sin(yaw / 2) * math.sin(pitch / 2)
        m.pose.orientation.y = math.cos(yaw / 2) * math.sin(pitch / 2)
        m.pose.orientation.z = math.sin(yaw / 2) * math.cos(pitch / 2)
        self.node.request('/gui/move_to/pose', m, GUICamera, self.Boolean, 5000)

    def send(self, batch, force=False):
        if force and self.camera_retries > 0:
            # The GUI ignores camera requests for a few seconds after start: repeat on the first resyncs only,
            # so the viewer can move the camera freely afterwards.
            self.camera_retries -= 1
            self.set_camera((-22.0, -27.0, 24.0), (-22.0, -6.5, 0.0))
        req = self.Pose_V()
        for name, xyz in batch.items():
            old = self.sent.get(name)
            if not force and old is not None and len(old) == len(xyz) and all(abs(a - b) < 1e-3 for a, b in zip(old, xyz)):
                continue
            p = req.pose.add()
            p.name = name
            p.position.x, p.position.y, p.position.z = xyz[:3]
            if xyz[2] < HIDDEN_BELOW:
                p.position.z = HIDDEN_Z
            if len(xyz) >= 6:
                r, pi_, yw = xyz[3], xyz[4], xyz[5]
                cr, sr, cp, sp, cy, sy = (math.cos(r / 2), math.sin(r / 2), math.cos(pi_ / 2), math.sin(pi_ / 2),
                                          math.cos(yw / 2), math.sin(yw / 2))
                p.orientation.w = cr * cp * cy + sr * sp * sy
                p.orientation.x = sr * cp * cy - cr * sp * sy
                p.orientation.y = cr * sp * cy + sr * cp * sy
                p.orientation.z = cr * cp * sy - sr * sp * cy
            else:
                yaw = xyz[3] if len(xyz) > 3 else 0.0
                p.orientation.z, p.orientation.w = math.sin(yaw / 2), math.cos(yaw / 2)
            self.sent[name] = tuple(xyz)
        if req.pose:
            ok, reply = self.node.request(self.service, req, self.Pose_V, self.Boolean, 3000)
            if not ok:
                raise ConnectionError('Mất kết nối Gazebo (cửa sổ 3D đã đóng?)')


# ------------------------------------------------------------------------------------------------ buffers
class Buffers:
    """Even buffer bays and odd conveyor-feed spots. A pallet type only ever takes a buffer of its own type."""
    def __init__(self, c):
        self.slots = {'even': [tuple(s) for s in c['inbound_pickup_slots']],
                      'odd': [tuple(s) for s in c['loose_pallet_spots']]}
        self.busy = {k: [False] * len(v) for k, v in self.slots.items()}
        odd = self.slots['odd']
        # Same spot preference as the factory controller: spots beside conveyor U758 first, then nearest x=-7.75.
        self.order = {'even': list(range(len(self.slots['even']))),
                      'odd': sorted(range(len(odd)), key=lambda s: (0 if (LG.U758[0] - .25) <= odd[s][0] <= (LG.U758[2] + .25) else 1,
                                                                     abs(odd[s][0] + 7.75)))}
        self.cond = asyncio.Condition()

    def occupied(self, kind):
        return sum(self.busy[kind])

    async def claim(self, kind):
        async with self.cond:
            while True:
                for idx in self.order[kind]:
                    if not self.busy[kind][idx]:
                        self.busy[kind][idx] = True
                        return idx
                await self.cond.wait()

    async def release(self, kind, idx):
        async with self.cond:
            self.busy[kind][idx] = False
            self.cond.notify_all()


@asynccontextmanager
async def _no_wait():
    yield


# ------------------------------------------------------------------------------------------------ the module
class DockingModule:
    def __init__(self, c, view=False, gazebo=None):
        self.c = c
        self.shift = float(c['cycle_duration_s'])
        self.days = int(c['days'])
        self.poses = {}
        self.view = view
        self.engine = SimEngine(self.poses, view=view, speed=float(c.get('view_speed_multiplier', 10)),
                                transmit=gazebo.send if gazebo else None)
        self.events = []
        self.flow = DF.DockFlow(c, self.engine, self.send, self.poses, not view, self.emit)
        self.flow.clock = lambda: self.engine.time
        self.flow._rng = random.Random(int(c.get('seed', 20261128)))
        self.buffers = Buffers(c)
        dest = str(c.get('odd_gt10_destination', 'kho')).lower()
        if dest not in ('kho', 'sorting'):
            raise ValueError('odd_gt10_destination must be "kho" or "sorting"')
        self.gt10_to_warehouse = dest == 'kho'
        self.hold = {'even': max(0.0, float(c.get('even_buffer_hold_s', 0))),
                     'odd': max(0.0, float(c.get('odd_buffer_hold_s', 0)))}
        self.n_docks = len(self.flow.docks)
        self.trucks = {}
        self.pallets = []
        self.waits = []           # crew waits: {'dock', 'kind', 'start', 'end'}
        self.helper_joins = []    # simulated time of each helper join
        self.truck_queue = None
        self.trucks_total = 0
        self.trucks_done = 0
        self.at_dock = [False] * self.n_docks     # truck parked at the door (docked .. last carton off)
        self.dock_busy = [False] * self.n_docks   # door in use (docked .. last pallet delivered)
        pool = self.flow.pool_size
        g = self.engine.gauges
        self.g_crew = Gauge(lambda: pool - self.flow.pool_free)
        self.g_helpers = Gauge(lambda: sum(1 for v in self.flow.helper.values() if v))
        self.g_primary = Gauge(lambda: sum(1 for v in self.flow.primary_on.values() if v))
        self.g_trucks_at_dock = Gauge(lambda: sum(self.at_dock))
        self.g_docks_busy = Gauge(lambda: sum(self.dock_busy))
        self.g_queue = Gauge(lambda: self.truck_queue.qsize() if self.truck_queue else 0)
        self.g_buf = {k: Gauge(lambda k=k: self.buffers.occupied(k)) for k in ('even', 'odd')}
        self.g_dock = [Gauge(lambda i=i: 1 if self.dock_busy[i] else 0) for i in range(self.n_docks)]
        self.g_dock_crew = [Gauge(lambda i=i: (1 if self.flow.primary_on.get(i) else 0) + (1 if self.flow.helper.get(i) else 0))
                            for i in range(self.n_docks)]
        g += [self.g_crew, self.g_helpers, self.g_primary, self.g_trucks_at_dock, self.g_docks_busy, self.g_queue,
              *self.g_buf.values(), *self.g_dock, *self.g_dock_crew]

    # -- plumbing used by DockFlow
    def send(self, changes, transmit=True):
        self.poses.update({n: tuple(v) for n, v in changes.items()})
        if self.view and transmit:
            self.engine.pending.update({n: tuple(v) for n, v in changes.items()})

    def emit(self, state, **kw):
        rec = {'t': round(self.engine.time, 3), 'state': state, **kw}
        self.events.append(rec)
        if state in ('DOCK_SLOT_WAIT', 'DOCK_GATE_WAIT'):
            self.waits.append({'dock': kw.get('dock'), 'kind': state, 'start': kw['start_s'], 'end': kw['end_s']})
        elif state == 'DOCK_HELPER_JOIN':
            self.helper_joins.append(self.engine.time)
        if self.view and state in ('TRUCK_DOCKED', 'TRUCK_DEPARTED', 'PALLET_IN_BUFFER'):
            print(f"[{fmt_clock(self.engine.time, self.shift)}] {state} {kw}", flush=True)

    def show_truck(self, i, visible):
        x, y, z, yaw = TS.truck_pose(self.flow.docks[i])
        self.send({f'truck_dock_{i}': (x, y, z if visible else -50.0, yaw)})

    def show_buffer_pallet(self, kind, idx, visible):
        s = self.buffers.slots[kind][idx]
        yaw = s[3] if kind == 'even' and len(s) > 3 else 0.0
        self.send({f'dk_{kind}_buf_{idx}': (s[0], s[1], 0.0 if visible else -5.0, yaw)})

    # -- processes
    async def truck_arrivals(self):
        next_id = 0
        for day in range(self.days):
            for tr in TP.build_day_plan(self.c, day, first_truck_id=next_id):
                await self.engine.until(tr['arrival_s'])
                self.trucks[tr['truck_id']] = {'truck': tr['truck_id'] + 1, 'day': day + 1, 'arrival_s': tr['arrival_s'],
                                               'pallets': len(tr['pallets']), 'cartons': tr['cartons']}
                self.emit('TRUCK_ARRIVAL', truck=tr['truck_id'] + 1, day=day + 1)
                self.truck_queue.put_nowait(tr)
            next_id += int(self.c['inbound_trucks_per_day'])

    async def dock_loop(self, i):
        dock_id = self.flow.docks[i]['id']
        batch = 0
        while True:
            tr = await self.truck_queue.get()
            rec = self.trucks[tr['truck_id']]
            rec.update(dock=dock_id, docked_s=self.engine.time)
            self.at_dock[i] = self.dock_busy[i] = True
            self.show_truck(i, True)
            self.emit('TRUCK_DOCKED', truck=rec['truck'], dock=dock_id)
            await self.flow.acquire_primary(i)
            rec['crew_s'] = self.engine.time
            pals = tr['pallets']
            for p_idx, pal in enumerate(pals):
                nxt = pals[p_idx + 1] if p_idx + 1 < len(pals) else None

                def unloaded(last=nxt is None, rec=rec, i=i):
                    if not last:
                        return
                    rec['departed_s'] = self.engine.time
                    self.at_dock[i] = False
                    self.show_truck(i, False)
                    self.emit('TRUCK_DEPARTED', truck=rec['truck'], dock=dock_id)
                await self.dock_pallet(i, batch, pal, nxt, rec, unloaded)
                batch += 1
            await self.flow.release_truck_crew(i)
            rec['done_s'] = self.engine.time
            self.dock_busy[i] = False
            self.trucks_done += 1
            # First come, first served for the shared crew: let trucks already waiting for a worker at other doors
            # take the released workers before this door picks its next truck (dock_flow alone would let this
            # door re-take its own worker at once and starve the others when the crew is short).
            await self.engine.until(self.engine.time + 1e-6)

    def destination(self, pal):
        """'even' = automated-warehouse inbound buffer, 'odd' = sorting conveyor feed. A pallet sent to the warehouse
        goes through the full even-pallet steps at the dock (pallet scan, SKU entry, stretch wrap)."""
        if pal['kind'] == 'even' or (pal['odd_type'] == 'gt10' and self.gt10_to_warehouse):
            return 'even'
        return 'odd'

    async def dock_pallet(self, i, batch, pal, nxt, rec, unloaded):
        kind = self.destination(pal)
        dock_id = self.flow.docks[i]['id']

        async def claim(_di, _dock_id, _k, n_cartons):
            t0 = self.engine.time
            idx = await self.buffers.claim(kind)
            prec = {'pallet': len(self.pallets) + 1, 'truck': rec['truck'], 'day': rec['day'], 'dock': dock_id,
                    'kind': kind, 'odd_type': pal['odd_type'], 'loai': 'chan' if pal['kind'] == 'even' else 'le_' + pal['odd_type'],
                    'cartons': n_cartons, 'buffer': idx + 1,
                    'stacked_s': t0, 'claim_s': self.engine.time}
            self.pallets.append(prec)
            if self.view:
                self.show_buffer_pallet(kind, idx, False)   # previous pallet of this buffer has left
            target = self.buffers.slots[kind][idx]

            async def consume(_i, _cartons):
                prec['delivered_s'] = self.engine.time
                self.emit('PALLET_IN_BUFFER', pallet=prec['pallet'], kind=kind, buffer=idx + 1, dock=dock_id)
                if self.view:
                    self.show_buffer_pallet(kind, idx, True)

                async def hand_over():
                    await self.engine.until(self.engine.time + self.hold[kind])
                    prec['released_s'] = self.engine.time
                    await self.buffers.release(kind, idx)
                    if self.view and self.hold[kind] > 0:
                        self.show_buffer_pallet(kind, idx, False)
                if self.hold[kind] > 0:
                    asyncio.get_running_loop().create_task(hand_over())
                else:
                    await hand_over()
            return kind, target, (_no_wait() if kind == 'odd' else None), consume

        await self.flow.prestage_and_deliver(i, batch, pal['cartons'], claim, desired_kind=kind,
                                             next_desired_kind=self.destination(nxt) if nxt else None,
                                             next_count=nxt['cartons'] if nxt else None, on_unloaded=unloaded)

    async def run(self):
        self.truck_queue = asyncio.Queue()
        self.trucks_total = self.days * int(self.c['inbound_trucks_per_day'])
        self.flow.initialize()
        for i in range(self.n_docks):
            self.show_truck(i, False)
        for kind in ('even', 'odd'):
            for idx in range(len(self.buffers.slots[kind])):
                self.show_buffer_pallet(kind, idx, False)
        tasks = [asyncio.create_task(self.truck_arrivals())] + [asyncio.create_task(self.dock_loop(i)) for i in range(self.n_docks)]

        def finished():
            for t in tasks:
                if t.done() and not t.cancelled() and t.exception() is not None:
                    raise t.exception()
            return self.trucks_done >= self.trucks_total
        try:
            await self.engine.run(finished)
        finally:
            for t in tasks:
                t.cancel()
            self.flow.stop_all_bg()
            if self.flow.ambient_task:
                self.flow.ambient_task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        return self.engine.time


def fmt_clock(t, shift=28800.0):
    day, rem = divmod(t, shift)
    return f'Ngày {int(day) + 1} {int(rem // 3600):02d}:{int(rem % 3600 // 60):02d}'


# ------------------------------------------------------------------------------------------------ KPI summary
def percentile(values, p):
    if not values:
        return 0.0
    v = sorted(values)
    k = (len(v) - 1) * p
    lo, hi = math.floor(k), math.ceil(k)
    return v[lo] + (v[hi] - v[lo]) * (k - lo)


def stats(values):
    return {'tb': (sum(values) / len(values)) if values else 0.0, 'min': min(values) if values else 0.0,
            'max': max(values) if values else 0.0, 'p95': percentile(values, .95), 'n': len(values)}


def summarize(m, module_params, wall_s):
    c, S, D = m.c, m.shift, m.days
    pool, n_docks = m.flow.pool_size, m.n_docks
    trucks = [m.trucks[k] for k in sorted(m.trucks)]
    pallets = m.pallets
    plan = TP.day_targets(c)
    end_t = m.engine.time
    n_hours = max(int(math.ceil(end_t / HOUR - 1e-9)), int(D * S / HOUR))

    wait_by_hour = defaultdict(float)
    for w in m.waits:
        add_interval(wait_by_hour, w['start'], w['end'])

    def window_sum(by_hour, t0, t1):
        return sum(v for h, v in by_hour.items() if t0 <= h * HOUR < t1)

    days = []
    for d in range(D):
        t0, t1 = d * S, (d + 1) * S
        in_win = [p for p in pallets if t0 <= p.get('delivered_s', -1) < t1]
        own = [t for t in trucks if t['day'] == d + 1]
        own_p = [p for p in pallets if p['day'] == d + 1]
        crew_assigned = window_sum(m.g_crew.by_hour, t0, t1)
        crew_wait = window_sum(wait_by_hour, t0, t1)
        done_t = max((t.get('done_s', math.inf) for t in own), default=t0)
        done_h = (done_t - t0) / HOUR if math.isfinite(done_t) else None
        days.append({
            'ngay': d + 1,
            'xe_den': sum(1 for t in trucks if t0 <= t['arrival_s'] < t1),
            'xe_giai_phong': sum(1 for t in trucks if t0 <= t.get('departed_s', -1) < t1),
            'xe_ke_hoach_xong_trong_ca': sum(1 for t in own if t.get('departed_s', math.inf) < t1),
            'thung': sum(p['cartons'] for p in in_win),
            'pallet_kho': sum(1 for p in in_win if p['kind'] == 'even'),
            'pallet_sorting': sum(1 for p in in_win if p['kind'] == 'odd'),
            'pallet_chan': sum(1 for p in in_win if p['loai'] == 'chan'),
            'pallet_le_gt10': sum(1 for p in in_win if p['odd_type'] == 'gt10'),
            'pallet_le_lt10': sum(1 for p in in_win if p['odd_type'] == 'lt10'),
            'ke_hoach_xong_gio': done_h,
            'ke_hoach_xong_trong_ca': done_h is not None and done_t <= t1 + 1e-6,
            'pallet_ke_hoach': len(own_p),
            'giai_phong_xe_phut': stats([(t['departed_s'] - t['arrival_s']) / 60 for t in own if 'departed_s' in t]),
            'cho_dock_phut': stats([(t['docked_s'] - t['arrival_s']) / 60 for t in own if 'docked_s' in t]),
            'cho_cong_nhan_phut': stats([(t['crew_s'] - t['docked_s']) / 60 for t in own if 'crew_s' in t]),
            'cn_phan_cong_pct': 100 * crew_assigned / (pool * S),
            'cn_cho_pct': 100 * crew_wait / (pool * S),
            'cn_lam_viec_pct': 100 * (crew_assigned - crew_wait) / (pool * S),
            'cn_chinh_pct': 100 * window_sum(m.g_primary.by_hour, t0, t1) / (pool * S),
            'xe_ton_cuoi_ca': sum(1 for t in trucks if t['arrival_s'] < t1 and t.get('departed_s', math.inf) >= t1),
            'cn_ho_tro_lan': sum(1 for t in m.helper_joins if t0 <= t < t1),
            'cn_ho_tro_gio': window_sum(m.g_helpers.by_hour, t0, t1) / HOUR,
            'dock_ban_pct': 100 * window_sum(m.g_docks_busy.by_hour, t0, t1) / (n_docks * S),
            'xe_tai_dock_pct': 100 * window_sum(m.g_trucks_at_dock.by_hour, t0, t1) / (n_docks * S),
        })

    hours = []
    for h in range(n_hours):
        t0, t1 = h * HOUR, (h + 1) * HOUR
        in_h = [p for p in pallets if t0 <= p.get('delivered_s', -1) < t1]
        hours.append({
            'gio': h + 1, 'ngay': int(t0 // S) + 1, 'gio_trong_ca': int((t0 % S) // HOUR) + 1,
            'xe_den': sum(1 for t in trucks if t0 <= t['arrival_s'] < t1),
            'xe_giai_phong': sum(1 for t in trucks if t0 <= t.get('departed_s', -1) < t1),
            'pallet_kho': sum(1 for p in in_h if p['kind'] == 'even'),
            'pallet_sorting': sum(1 for p in in_h if p['kind'] == 'odd'),
            'thung': sum(p['cartons'] for p in in_h),
            'cn_lam_viec_pct': 100 * (m.g_crew.by_hour.get(h, 0) - wait_by_hour.get(h, 0)) / (pool * HOUR),
            'cn_chinh_pct': 100 * m.g_primary.by_hour.get(h, 0) / (pool * HOUR),
            'cn_cho_pct': 100 * wait_by_hour.get(h, 0) / (pool * HOUR),
            'dock_ban_pct': 100 * m.g_docks_busy.by_hour.get(h, 0) / (n_docks * HOUR),
            'buffer_chan_tb': m.g_buf['even'].by_hour.get(h, 0) / HOUR,
            'buffer_le_tb': m.g_buf['odd'].by_hour.get(h, 0) / HOUR,
            'xe_cho_tb': m.g_queue.by_hour.get(h, 0) / HOUR,
        })

    # Everything below is measured inside the assessment period [0, days x shift]. The run itself continues until
    # every truck is unloaded; the work after the period is reported separately.
    period = D * S
    in_period = lambda g: window_sum(g.by_hour, 0, period)  # noqa: E731
    docks = []
    for i, d in enumerate(m.flow.docks):
        served = [t for t in trucks if t.get('dock') == d['id'] and t.get('departed_s', math.inf) < period]
        dp = [p for p in pallets if p['dock'] == d['id'] and p.get('delivered_s', math.inf) < period]
        wait = sum(max(0.0, min(w['end'], period) - w['start']) for w in m.waits if w['dock'] == d['id'])
        docks.append({'dock': d['id'], 'xe': len(served), 'pallet_kho': sum(1 for p in dp if p['kind'] == 'even'),
                      'pallet_sorting': sum(1 for p in dp if p['kind'] == 'odd'), 'thung': sum(p['cartons'] for p in dp),
                      'ban_pct': 100 * in_period(m.g_dock[i]) / period, 'cho_pct': 100 * wait / period,
                      'cong_nhan_tb': in_period(m.g_dock_crew[i]) / period})

    total_wait = window_sum(wait_by_hour, 0, period)
    delivered = [p for p in pallets if p.get('delivered_s', math.inf) < period]
    released = [t for t in trucks if t.get('departed_s', math.inf) < period]
    fastest = min(((t['departed_s'] - t['arrival_s']) for t in trucks if 'departed_s' in t), default=0.0)
    gt10_kho = m.gt10_to_warehouse
    req = {'xe': plan['trucks'], 'thung': plan['trucks'] * plan['cartons_per_truck'],
           'pallet_kho': plan['even'] + (plan['odd_gt10'] if gt10_kho else 0),
           'pallet_sorting': plan['odd_lt10'] + (0 if gt10_kho else plan['odd_gt10']),
           'pallet_chan': plan['even'], 'pallet_le_gt10': plan['odd_gt10'], 'pallet_le_lt10': plan['odd_lt10']}
    out = {
        'thoi_diem_xuat': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
        'thong_so': module_params, 'cau_hinh': {k: c[k] for k in module_params if k in c},
        'so_cua_dock': n_docks, 'cua_dock_ids': [d['id'] for d in m.flow.docks], 'cong_nhan': pool,
        'buffer_chan': len(m.buffers.slots['even']), 'buffer_le': len(m.buffers.slots['odd']),
        'le_gt10_di_kho': gt10_kho,
        'yeu_cau_ngay': req, 'ky_danh_gia_s': period, 'ket_thuc_s': end_t, 'wall_s': wall_s,
        'tong': {
            'xe': len(released), 'xe_den': sum(1 for t in trucks if t['arrival_s'] < period),
            'pallet_kho': sum(1 for p in delivered if p['kind'] == 'even'),
            'pallet_sorting': sum(1 for p in delivered if p['kind'] == 'odd'),
            'pallet_chan': sum(1 for p in delivered if p['loai'] == 'chan'),
            'pallet_le_gt10': sum(1 for p in delivered if p['loai'] == 'le_gt10'),
            'pallet_le_lt10': sum(1 for p in delivered if p['loai'] == 'le_lt10'),
            'thung': sum(p['cartons'] for p in delivered),
        },
        'sau_ky': {'xe': len(trucks) - len(released), 'pallet': len(pallets) - len(delivered),
                   'gio': max(0.0, end_t - period) / HOUR},
        # Trucks that cannot be finished inside the period even with free capacity: the ones arriving within the
        # fastest truck unloading time before the period ends, plus one being unloaded.
        'xe_vat_ky_cho_phep': int(math.ceil(fastest / float(c['inbound_truck_interval_s']))) + 1,
        'giai_phong_xe_nhanh_nhat_phut': fastest / 60,
        'giai_phong_xe_phut': stats([(t['departed_s'] - t['arrival_s']) / 60 for t in trucks if 'departed_s' in t]),
        'cho_dock_phut': stats([(t['docked_s'] - t['arrival_s']) / 60 for t in trucks if 'docked_s' in t]),
        'cho_cong_nhan_phut': stats([(t['crew_s'] - t['docked_s']) / 60 for t in trucks if 'crew_s' in t]),
        'dock_ban_phut_xe': stats([(t['done_s'] - t['docked_s']) / 60 for t in trucks if 'done_s' in t]),
        'cn_phan_cong_pct': 100 * in_period(m.g_crew) / (pool * period),
        'cn_cho_pct': 100 * total_wait / (pool * period),
        'cn_chinh_pct': 100 * in_period(m.g_primary) / (pool * period),
        'cn_ho_tro_pct': 100 * in_period(m.g_helpers) / (pool * period),
        'cn_ho_tro_lan': sum(1 for t in m.helper_joins if t < period), 'cn_ho_tro_gio': in_period(m.g_helpers) / HOUR,
        'dock_ban_pct': 100 * in_period(m.g_docks_busy) / (n_docks * period),
        'xe_tai_dock_pct': 100 * in_period(m.g_trucks_at_dock) / (n_docks * period),
        'buffer_chan_tb': in_period(m.g_buf['even']) / period, 'buffer_chan_max': m.g_buf['even'].max,
        'buffer_le_tb': in_period(m.g_buf['odd']) / period, 'buffer_le_max': m.g_buf['odd'].max,
        'xe_cho_max': m.g_queue.max,
        'ngay': days, 'gio': hours, 'cua_dock': docks, 'xe': trucks, 'pallet': pallets,
    }
    out['cn_lam_viec_pct'] = out['cn_phan_cong_pct'] - out['cn_cho_pct']
    return out


# ------------------------------------------------------------------------------------------------ entry point
def main():
    ap = argparse.ArgumentParser(description='Module 1 - Docking')
    ap.add_argument('--config', default=str(DEFAULT_CONFIG))
    ap.add_argument('--days', type=int)
    ap.add_argument('--view', action='store_true', help='xem 3D khu dock trong Gazebo')
    ap.add_argument('--out', help='thư mục kết quả (mặc định reports/docking, khi xem 3D: reports/docking/xem-3d)')
    ap.add_argument('--no-report', action='store_true')
    ap.add_argument('--set', action='append', default=[], metavar='KHOA=GIA_TRI',
                    help='ghi đè 1 thông số của docking_config.json, ví dụ --set dock_worker_pool=6')
    args = ap.parse_args()
    overrides = {'days': args.days} if args.days else {}
    for item in args.set:
        key, _, raw = item.partition('=')
        try:
            overrides[key.strip()] = json.loads(raw)
        except json.JSONDecodeError:
            overrides[key.strip()] = raw
    c, params = load_config(args.config, overrides)
    gazebo = None
    if args.view:
        gazebo = GazeboLink()
        gazebo.wait_ready()
    m = DockingModule(c, view=args.view, gazebo=gazebo)
    print(f"Module Docking: {c['days']} ngày x {c['cycle_duration_s'] / 3600:g} giờ, {c['inbound_trucks_per_day']} xe/ngày, "
          f"{m.n_docks} cửa, {m.flow.pool_size} công nhân, xe đến mỗi {c['inbound_truck_interval_s']:g} giây.", flush=True)
    t0 = time.perf_counter()
    try:
        asyncio.run(m.run())
    except (KeyboardInterrupt, ConnectionError) as exc:
        print(f'Dừng mô phỏng: {exc or "người dùng dừng"}', flush=True)
    wall = time.perf_counter() - t0
    result = summarize(m, params, wall)
    tg = result['tong']
    print(f"Xong sau {wall:.0f} giây máy. Trong {m.days} ca: {tg['xe']} xe, {tg['pallet_kho']} pallet tới buffer kho, "
          f"{tg['pallet_sorting']} pallet tới cấp băng sorting, {tg['thung']} thùng. Sau kỳ dỡ nốt {result['sau_ky']['xe']} xe trong "
          f"{result['sau_ky']['gio']:.2f} giờ.", flush=True)
    out_dir = Path(args.out) if args.out else ROOT / 'reports' / 'docking' / ('xem-3d' if args.view else '')
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / 'events.jsonl').write_text('\n'.join(json.dumps(e, ensure_ascii=False) for e in m.events), encoding='utf-8')
    summary = {k: v for k, v in result.items() if k not in ('xe', 'pallet', 'gio')}
    (out_dir / 'ket_qua_docking.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
    if not args.no_report:
        from report_docking import export
        path = export(result, out_dir)
        print(f'Báo cáo Excel: {path}', flush=True)


if __name__ == '__main__':
    main()
