"""Finished-carton trolleys: P1 desk -> transfer lift -> CAD 5.2 1 ground-floor AGV drop -> manual staging.

One finished trolley holds `finished_trolley_capacity` packed cartons (config.json, 64). When the finished trolley of a
P1 desk is full, an AGV of one of the four transfer lifts ("Thang 01-04" in CAD 5.2 1) brings an empty trolley to the
desk, takes the full one, rides its lift down, drives along the ground-floor dock aisle to the AGV drop point of a
dock and backs out; a worker pushes the trolley into the trolley block of that dock.

Display-only flow of the 3D view (File 31). It never holds P1 packing (the desk keeps a spare finished trolley) and
the AGVs are kept out of the AGV report. ASSUMPTIONS: an empty finished trolley is ready at the lift whenever an
AGV returns (return flow not modelled); the trucks take all staged trolleys at the end of every shift.
"""
import asyncio
from contextlib import asynccontextmanager
import math

import agv_network as AN
from cad52_station_points import outbound_plan
from sdf_parts import HIDDEN_Z


PLAN = outbound_plan()
LIFTS = tuple(map(tuple, PLAN['lifts']))
DOCKS = PLAN['docks']
AISLE_Y = PLAN['aisle_y']    # dock aisle east of LANE_JOIN_X (CAD 5.2 1 cyan lane lines y -3.38 / -2.22)
# West of LANE_JOIN_X the CAD lane runs lower (y -4.82 / -3.66), south of the loose-pallet spots and the palletising
# area; it jogs north to the dock aisle at x 1.79..2.96 (cad521_outbound.json 'floor1').
WEST_LANE_Y = PLAN['floor1']['west_lane_y']
LANE_JOIN_X = PLAN['floor1']['lane_join_x']
LIFT_EXIT_X = 1.9            # lifts 3 and 4 open east onto this north-south lane
NORTH = math.pi / 2
HIDDEN = (0., 0., HIDDEN_Z, 0.)
LIFT_SPEED = .8              # m/s, transfer lifts of the finished trolleys (ASSUMPTION, no data yet)
WORKER_SPEED = .8            # m/s, pushing a loaded trolley
DEFAULT_CAPACITY = 64


def drop_xy(dock):
    x0, y0, x1, y1 = dock['drop']
    return ((x0+x1)/2, (y0+y1)/2)


def lift_exit_x(index):
    return LIFTS[index][0] if index < 2 else LIFT_EXIT_X


def lane_y(x):
    """y of the ground-floor AGV lane at x (CAD 5.2 1): the west lane, or the dock aisle east of the jog."""
    return WEST_LANE_Y if x < LANE_JOIN_X - 1e-6 else AISLE_Y


def exit_lane_y(index):
    """Lifts 1-2 (west, CAD "Thang 01/02") come down onto the west lane; lifts 3-4 open onto the dock aisle."""
    return WEST_LANE_Y if lift_exit_x(index) < LIFT_EXIT_X - 1e-6 else AISLE_Y


def ground_segments():
    """Ground-floor AGV lanes of the outbound flow (CAD 5.2 1): lift exits, the west lane (lifts 1-2) with its jog onto
    the dock aisle, the dock aisle and one spur per AGV drop point."""
    segs = []
    by_exit = {}
    for index, (x, y) in enumerate(LIFTS):
        ex = lift_exit_x(index)
        if abs(ex - x) > 1e-3:
            segs.append((x, y, ex, y))
        by_exit[ex] = max(by_exit.get(ex, exit_lane_y(index)), y)
    segs += [(ex, top, ex, WEST_LANE_Y if ex < LIFT_EXIT_X - 1e-6 else AISLE_Y) for ex, top in by_exit.items()]
    west = sorted(ex for ex in by_exit if ex < LIFT_EXIT_X - 1e-6)
    for a, b in zip(west, west[1:] + [LANE_JOIN_X]):
        segs.append((a, WEST_LANE_Y, b, WEST_LANE_Y))
    if west:
        segs.append((LANE_JOIN_X, WEST_LANE_Y, LANE_JOIN_X, AISLE_Y))
    x_end = max(drop_xy(d)[0] for d in DOCKS)
    stops = sorted({LIFT_EXIT_X, LANE_JOIN_X, *(drop_xy(d)[0] for d in DOCKS)})
    segs += [(a, AISLE_Y, b, AISLE_Y) for a, b in zip(stops, stops[1:])]
    for dock in DOCKS:
        x, y = drop_xy(dock)
        segs.append((x, AISLE_Y, x, y))
    return segs


def ground_route(index, dock):
    """Polyline from lift `index` to the AGV drop point of `dock` (lift exit -> lane -> dock aisle -> spur)."""
    x, y = LIFTS[index]
    ex = lift_exit_x(index)
    drop = drop_xy(dock)
    points = [(x, y)] + ([(ex, y)] if abs(ex - x) > 1e-3 else [])
    if exit_lane_y(index) == WEST_LANE_Y:
        points += [(ex, WEST_LANE_Y), (LANE_JOIN_X, WEST_LANE_Y)]
        ex = LANE_JOIN_X
    return (*points, (ex, AISLE_Y), (drop[0], AISLE_Y), drop)


def worker_route(dock, slot):
    x, y = drop_xy(dock)
    sx, sy = slot
    return ((x, y), (sx, y), (sx, sy)) if abs(sx-x) > .001 else ((x, y), (sx, sy))


def floor_label(scene, glyph, x, y, cap):
    scale = cap / glyph['cap']
    return [scene.box(f'paint_{i}', x + ((l+r)/2-glyph['w']/2)*scale,
                      y + (glyph['h']/2-(t+b)/2)*scale, .009,
                      (r-l)*scale, (b-t)*scale, .002, '.96 .97 .84 1')
            for i, (l, t, r, b) in enumerate(glyph['rects'])]


def models(scene, lg):
    from bien_ten import load_cache

    result = []
    glyphs = load_cache()
    trolley = scene.place(scene.trolley_parts(), 0, 0, 0)
    goods = scene.box('finished_cartons', 0, 0, .88, 1.08, .68, 1.16, '.69 .47 .25 1')
    cart_mesh = scene.merge_boxes('finished_transport_cart', trolley)
    parked_mesh = scene.merge_boxes('finished_staged_cart', [*trolley, goods])
    agv_mesh = scene.merge_boxes('finished_transport_agv', scene.place(scene.agv_parts(), 0, 0, 0))
    worker_mesh = {part: scene.merge_boxes(f'finished_worker_{part}',
                                           [scene.box(f'{part}{i}', *p) for i, p in enumerate(parts)])
                   for part, parts in lg.WORKER_PARTS.items()}
    for index, (x, y) in enumerate(LIFTS):
        cabin = scene.box('platform', 0, 0, -.06, 2.4, 2., .12, '.12 .55 .68 1')
        result.append(scene.model(f'finished_lift_{index}', (x, y, 0, 0), [cabin]))
        height = scene.LEVELS[-1] + 2
        guides = [scene.box(f'guide{side}', side*1.15, .9, height/2, .12, .12, height, '.12 .55 .68 1')
                  for side in (-1, 1)] if index < 2 else [
                  scene.box(f'guide{side}', -.9, side, height/2, .12, .12, height, '.12 .55 .68 1')
                  for side in (-1, 1)]
        result.append(scene.model(f'finished_lift_guides_{index}', (x, y, 0, 0), guides))
        result.append(scene.model(f'finished_agv_{index}', HIDDEN, agv_mesh))
        result.append(scene.model(f'finished_trolley_{index}', HIDDEN, cart_mesh))
        result.append(scene.model(f'finished_load_{index}', HIDDEN, [goods]))
        for name in lg.operator_pose(99100+index, 0, 0, 0):
            result.append(scene.model(name, HIDDEN, worker_mesh[name.rsplit('_', 1)[1]]))

    for dock in DOCKS:
        did = dock['id']
        marks = [scene.rect_box(dock['drop'], .001, .008, '.05 .49 .22 1')]
        x_center, y_center = drop_xy(dock)
        for text, y_offset, cap in [('ĐIỂM THẢ AGV', .2, .15), (f'DOCK {did:02d}', -.25, .20)]:
            if text in glyphs:
                marks.extend(floor_label(scene, glyphs[text], x_center, y_center+y_offset, cap))
        for n, (x, y) in enumerate(dock['staging']):
            marks.extend(scene.spot_marks((x-.46, y-.65, x+.46, y+.65)))
            result.append(scene.model(f'finished_staged_{did}_{n}', HIDDEN, parked_mesh))
        # The trolley a worker pushes from the drop point into the block (one per dock: the drop is exclusive).
        result.append(scene.model(f'finished_push_trolley_{did}', HIDDEN, cart_mesh))
        result.append(scene.model(f'finished_push_load_{did}', HIDDEN, [goods]))
        result.append(scene.model(f'finished_dock_{did}', (0, 0, 0, 0),
                                  scene.merge_boxes(f'finished_dock_markings_{did}', marks)))
    x_end = drop_xy(DOCKS[-1])[0]
    route_marks = [scene.line_box((LANE_JOIN_X, AISLE_Y+dy, x_end, AISLE_Y+dy), .045, .006, '.12 .65 .75 1')
                   for dy in (-.58, .58)]
    route_marks += [scene.line_box((LIFTS[0][0], WEST_LANE_Y+dy, LANE_JOIN_X, WEST_LANE_Y+dy), .045, .006, '.12 .65 .75 1')
                    for dy in (-.58, .58)]
    result.append(scene.model('finished_ground_aisle', (0, 0, 0, 0), route_marks))
    return result


class FinishedOutbound:
    def __init__(self, controller):
        self.k = controller
        self.capacity = max(1, int(controller.C.get('finished_trolley_capacity') or DEFAULT_CAPACITY))
        self.packed_at = {}                                  # (floor, P1 desk) -> cartons on its finished trolley
        self.jobs = asyncio.Queue()                          # full finished trolleys waiting for an AGV
        self.occupied = {dock['id']: {} for dock in DOCKS}  # dock -> {slot: model} parked or reserved
        self.claimed = set()                                 # docks whose AGV drop point is in use
        self.shifts_cleared = 0
        self.workers = asyncio.Queue()
        for index in range(len(LIFTS)):
            self.workers.put_nowait(99100 + index)
        self.net = AN.Network(ground_segments())
        self.ground = AN.Traffic(self.net)
        self.stats = {'full_trolleys': 0, 'staged': 0, 'truck_pickups': 0, 'trolleys_to_trucks': 0,
                      'forklift_crossings': 0, 'forklift_wait_s': 0., 'max_forklift_wait_s': 0.}

    # ------------------------------------------------------------------ hooks from the controller
    def initial_count(self, floor, station):
        """Cartons already on the finished trolley of a desk at the start (ASSUMPTION, steady state carried over from
        the previous shift): the desks are staggered evenly over 0..capacity-1, so with every desk packing at the
        same steady rate the trolleys become full one after the other at an even interval instead of all together."""
        floors = list(self.k.LG.floors())
        n = len(self.k.LG.P1_STATIONS) * len(floors)
        rank = station * len(floors) + floors.index(floor)   # interleave the floors: neighbours in time differ in floor
        return (rank * self.capacity) // n

    def packed(self, floor, station):
        """A P1 desk set one packed carton on its finished trolley."""
        key = (floor, station)
        count = self.packed_at.get(key, self.initial_count(floor, station)) + 1
        if count >= self.capacity:
            count = 0
            self.stats['full_trolleys'] += 1
            self.jobs.put_nowait(key)
        self.packed_at[key] = count

    def crossing_nodes(self, x, y=None):
        """Lane nodes where a forklift crosses the AGV lane at x (default: the lane at x)."""
        y = lane_y(x) if y is None else y
        return [n for n, (px, py) in self.net.pos.items() if abs(px - x) < 1.0 and abs(py - y) < .6]

    @asynccontextmanager
    async def forklift_crossing(self, lane, x, *legs):
        """Reserve the dock aisle where inbound forklift `lane` crosses it at x while it drives the straight `legs` (m).
        The forklift waits only for an AGV already booked through the crossing; AGVs plan around the forklift. The
        booking ends when the forklift is clear, at the latest after the legs' travel time + 4 s margin."""
        k = self.k
        owner = f'forklift_{lane}'
        hold = 4. + sum(k.SCurve(max(.01, d), k.C['agv_speed'], k.C['agv_acceleration'], k.C['agv_jerk']).duration
                        for d in legs)
        t0 = k.scheduler.time
        await self.ground.acquire_timed(owner, [(n, 0., hold) for n in self.crossing_nodes(x)],
                                        lambda: k.scheduler.time, k.engine.until, lambda: k.STOP_REQUESTED)
        waited = max(0., k.scheduler.time - t0)
        self.stats['forklift_crossings'] += 1
        self.stats['forklift_wait_s'] += waited
        self.stats['max_forklift_wait_s'] = max(self.stats['max_forklift_wait_s'], waited)
        try:
            yield
        finally:
            self.ground.release_timed(owner)

    def start(self):
        return [asyncio.create_task(self.serve(i, xy)) for i, xy in enumerate(LIFTS)]

    # ------------------------------------------------------------------ docks
    def _pick_dock(self, lift_xy):
        free = [d for d in DOCKS if d['id'] not in self.claimed
                and len(self.occupied[d['id']]) < len(d['staging'])]
        if not free:
            return None
        # Spread the trolleys over the docks; between equally filled docks take the nearest one.
        return min(free, key=lambda d: (len(self.occupied[d['id']]), abs(drop_xy(d)[0] - lift_xy[0])))

    def _trucks_due(self):
        """ASSUMPTION: at the end of every shift the trucks take every trolley already parked in the blocks.
        Checked whenever the flow needs a dock (no far-future timer: a lone timer would let the fast run skip ahead)."""
        k = self.k
        shift = float(k.C.get('cycle_duration_s') or 28800)
        ended = int(k.scheduler.time // shift)
        if ended <= self.shifts_cleared:
            return
        self.shifts_cleared = ended
        gone = {}
        for slots in self.occupied.values():
            for slot, name in list(slots.items()):
                if name is not None:
                    gone[name] = HIDDEN
                    del slots[slot]
        if gone:
            k.send(gone)
        self.stats['truck_pickups'] += 1
        self.stats['trolleys_to_trucks'] += len(gone)
        k.loose_event('FINISHED_TROLLEYS_TO_TRUCKS', trolleys=len(gone))

    async def claim_dock(self, lift_xy, floor, station, lift):
        k = self.k
        shift = float(k.C.get('cycle_duration_s') or 28800)
        reported = False
        while True:
            self._trucks_due()
            dock = self._pick_dock(lift_xy)
            if dock is not None:
                break
            if not reported:
                k.loose_event('FINISHED_DOCKS_FULL', floor=floor, p1_station=station, lift=lift)
                reported = True
            # A drop point frees when its worker has parked; the blocks empty at the end of the shift.
            next_shift = (int(k.scheduler.time // shift) + 1) * shift
            await k.engine.until(min(next_shift, k.scheduler.time + 5.))
            if k.STOP_REQUESTED or not k.engine.running:
                raise asyncio.CancelledError()
        did = dock['id']
        slot = min(set(range(len(dock['staging']))) - set(self.occupied[did]))
        self.claimed.add(did)
        self.occupied[did][slot] = None
        return dock, slot

    # ------------------------------------------------------------------ one AGV + lift
    async def serve(self, index, lift_xy):
        k = self.k
        LG = k.LG
        ground = LG.LEVELS[0]
        lift = f'finished_lift_{index}'
        agv = f'finished_agv_{index}'
        trolley = f'finished_trolley_{index}'
        cargo = f'finished_load_{index}'
        speed = float(k.C.get('p1_agv_speed') or 1.)
        cabin = [ground]
        yaw0 = -NORTH if index < 2 else 0.
        # The AGV waits in its lift cabin under an empty finished trolley.
        k.send({lift: (*lift_xy, ground, 0.), agv: (*lift_xy, ground, yaw0), trolley: (*lift_xy, ground, yaw0)})

        def full(pose):
            return {cargo: pose}

        async def ride(z, loaded):
            if abs(cabin[0] - z) < 1e-6:
                return
            yaw = k.poses[agv][3]
            states = {lift: (*lift_xy, z, 0.), agv: (*lift_xy, z, yaw), trolley: (*lift_xy, z, yaw)}
            if loaded:
                states[cargo] = (*lift_xy, z, yaw)
            await k.engine.move(states, duration=abs(z - cabin[0])/LIFT_SPEED + 2., exact=True)
            cabin[0] = z

        while not k.STOP_REQUESTED:
            floor, station = await self.jobs.get()
            z = LG.LEVELS[floor-1]
            sx, sy, syaw = LG.FF.p1_finished_trolley_xy_yaw(station)
            k.loose_event('FINISHED_AGV_DISPATCHED', floor=floor, p1_station=station, lift=index+1)
            # 1. Up to the floor of the desk, then along that floor's AGV network (time-window reservations
            #    shared with the floor's U1 / U2 / P1 AGVs) to the finished trolley of the desk.
            await ride(z, False)
            await k.agv_trip(floor, agv, (sx, sy), None, speed, k.Load(trolley, syaw), record=False)
            # 2. Leave the empty trolley as the desk's next one and take the full trolley.
            k.send({trolley: HIDDEN})
            await k.engine.until(k.scheduler.time + 2*k.LOAD_LIFT_S)
            # The cartons drawn on the desk's trolley leave with it (the AGV shows them as one load): the trolley
            # left at the desk starts empty.
            on_trolley = {c: HIDDEN for c in k._p1_carton_models(floor, station)
                          if c in k.poses and math.dist(k.poses[c][:2], (sx, sy)) < .9 and abs(k.poses[c][2] - z) < 2.5}
            k.send({trolley: (sx, sy, z, syaw), cargo: (sx, sy, z, syaw), **on_trolley})
            k.loose_event('FINISHED_TROLLEY_PICKED_UP', floor=floor, p1_station=station, lift=index+1)
            await k.agv_trip(floor, agv, lift_xy, None, speed, k.Load(trolley, None, full), record=False)
            # 3. Down to the ground floor, claim a dock and drive to its AGV drop point.
            await ride(ground, True)
            dock, slot = await self.claim_dock(lift_xy, floor, station, index+1)
            did = dock['id']
            drop = drop_xy(dock)
            await k.agv_trip(1, agv, drop, None, speed, k.Load(trolley, NORTH, full),
                             traffic=self.ground, record=False)
            push_trolley, push_load = f'finished_push_trolley_{did}', f'finished_push_load_{did}'
            at_drop = (*drop, ground, NORTH)
            k.send({trolley: HIDDEN, cargo: HIDDEN, push_trolley: at_drop, push_load: at_drop})
            k.loose_event('FINISHED_AGV_DROPPED', floor=floor, p1_station=station, dock=did, slot=slot, lift=index+1)
            k.background_tasks.append(asyncio.create_task(self.park(agv, dock, slot, floor, station, index+1)))
            # 4. Back out of the drop point and return to the lift, where an empty trolley is waiting.
            await k.agv_trip(1, agv, lift_xy, None, speed, None, traffic=self.ground, record=False)
            k.send({trolley: (*lift_xy, ground, k.poses[agv][3])})

    async def park(self, agv, dock, slot, floor, station, lift):
        """A worker takes the trolley from the AGV drop point once the AGV has backed out and parks it in the block."""
        k = self.k
        did = dock['id']
        drop = drop_xy(dock)
        target = dock['staging'][slot]
        push_trolley, push_load = f'finished_push_trolley_{did}', f'finished_push_load_{did}'
        ground = k.LG.LEVELS[0]
        while math.dist(k.poses[agv][:2], drop) < 1.3 and not k.STOP_REQUESTED:
            await k.engine.until(k.scheduler.time + .5)
        worker = await self.workers.get()
        staged = False
        try:
            yaw = NORTH

            def frame(x, y, heading, swing=0.):
                wx, wy = x-1.08*math.cos(heading), y-1.08*math.sin(heading)
                return {push_trolley: (x, y, ground, heading), push_load: (x, y, ground, heading),
                        **k.LG.operator_pose(worker, wx, wy, heading, bend=.14, arm=1.04, swing=swing, z0=ground)}

            k.send(frame(*drop, yaw))
            k.loose_event('FINISHED_WORKER_PICKED_UP', floor=floor, p1_station=station, dock=did, slot=slot, lift=lift)
            path = worker_route(dock, target)
            for a, b in zip(path, path[1:]):
                distance = math.dist(a, b)
                if distance < .001:
                    continue
                heading = math.atan2(b[1]-a[1], b[0]-a[0])
                previous, turn = yaw, math.remainder(heading-yaw, math.tau)
                if abs(turn) > .001:
                    await k.engine.move(frame(*a, heading), duration=abs(turn)/1.6, exact=True,
                                        transform=lambda q: frame(*a, previous+turn*q))
                steps = max(1, round(distance/.75))
                await k.engine.move(frame(*b, heading), duration=distance/WORKER_SPEED, exact=True,
                                    transform=lambda q: frame(a[0]+(b[0]-a[0])*q, a[1]+(b[1]-a[1])*q, heading,
                                                          .3*math.sin(math.tau*steps*q)))
                yaw = heading
            parked = f'finished_staged_{did}_{slot}'
            k.send({parked: (*target, ground, NORTH), push_trolley: HIDDEN, push_load: HIDDEN,
                    **{name: HIDDEN for name in k.LG.operator_pose(worker, 0, 0, 0)}})
            staged = True
            self.stats['staged'] += 1
            k.loose_event('FINISHED_TROLLEY_STAGED', floor=floor, p1_station=station, dock=did, slot=slot, lift=lift)
        finally:
            self.workers.put_nowait(worker)
            if staged:
                self.occupied[did][slot] = f'finished_staged_{did}_{slot}'
            else:
                self.occupied[did].pop(slot, None)
            self.claimed.discard(did)
