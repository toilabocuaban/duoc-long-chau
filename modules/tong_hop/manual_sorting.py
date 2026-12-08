"""Manual trolleys from the west sorting take-off to the CAD 5.2 upper-floor zones (3D view, File 31 only).

A worker pushes a whole trolley loaded with cartons from the take-off of sorting branch 0 to the cold room, the even
box picking zone or the special goods picking zone, parks it in a free place of the zone and pushes the oldest trolley
of the zone (emptied by the zone) back to the take-off, where it is loaded again.

Display only: no carton is taken out of the U1 flow and nothing is counted in the output report. Every zone starts
with INITIAL_PER_ZONE loaded trolleys and the take-off with one loaded trolley. ASSUMPTIONS (no data yet): one trip
per floor every TRIP_INTERVAL_S, zones served in turn, LOAD_S to load a trolley at the take-off.
"""
import asyncio
import math

import loose_goods as LG
from sdf_parts import HIDDEN_Z


# Metres in the scene datum. Traced from the annotated plan using its 13.8 m bays.
COLD_ROOM = (-50.25, -9.90, -43.35, -3.25)
COLD_DOOR_Y = -4.85
COLD_DOOR_WIDTH = 1.25
AISLE_X = -33.2
AISLE_Y = COLD_DOOR_Y
BRANCH = 0
SPEED = .8
ZONES = {
    'cold': ('PHÒNG LẠNH', COLD_ROOM, (-46.8, COLD_DOOR_Y)),
    'even': ('KHU VỰC PICK BOX CHẴN', (-41.75, -9.9, -27.95, 0.), (-35., -6.5)),
    'returns': ('KHU VỰC XỬ LÝ HÀNG HOÀN VỀ', (-27.95, -9.9, -14.15, 0.), (-23.5, -6.5)),
    'special': ('KHU VỰC PICK HÀNG ĐẶC BIỆT', (-14.15, -9.9, -.35, 0.), (-7.4, -6.5)),
}
FLOOR_ZONES = {2: ('cold', 'even', 'returns', 'special'), 3: ('special',)}   # zones drawn (marks, walls, rack)
TROLLEY_ZONES = {2: ('cold', 'even', 'special'), 3: ('special',)}           # zones served by trolleys
RACK_OFFSET = 1.35
RACK_SHELF_Z = .70
SLOTS_PER_ZONE = 3          # parking places of a zone (trolley 1.2 m along y, 1.1 m apart)
INITIAL_PER_ZONE = 2        # loaded trolleys in every zone at the start
SLOT_Y = -7.2               # parking row, south of the aisle y = AISLE_Y
SLOT_DX = {'cold': (-1.6, -.5, .6)}   # x of the places from the zone point; others: west of the special zone rack
SLOT_DX_DEFAULT = (-4.0, -2.9, -1.8)
TRIP_INTERVAL_S = 900.
LOAD_S = 120.
PUSH_BACK = 1.08            # worker behind the trolley centre


def pickup(floor):
    x, y, z = LG.route(floor, 0., BRANCH)[-1]
    return (x - 1.85, y), (x, y, z)


def slots(zone):
    x, _ = ZONES[zone][2]
    return [(x + dx, SLOT_Y) for dx in SLOT_DX.get(zone, SLOT_DX_DEFAULT)[:SLOTS_PER_ZONE]]


def route(floor, zone, slot_xy):
    """Take-off -> west aisle -> zone aisle -> parking place (axis-aligned legs)."""
    start, _ = pickup(floor)
    sx, sy = slot_xy
    via = [(COLD_ROOM[2], COLD_DOOR_Y)] if zone == 'cold' else []   # through the cold room door
    return (start, (AISLE_X, start[1]), (AISLE_X, AISLE_Y), *via, (sx, AISLE_Y), (sx, sy))


def trolley_names(floor):
    n = sum(SLOTS_PER_ZONE for _ in TROLLEY_ZONES.get(floor, ()))
    return [f'manual_trolley_{floor}_{i}' for i in range(n)]


def models(scene, floors):
    out = []
    hidden = (0, 0, HIDDEN_Z, 0)
    trolley = scene.place(scene.trolley_parts(), 0, 0, 0)
    trolley.append(scene.box('push_handle', -.68, 0, 1.1, .14, .6, .045, scene.ROLLER))
    trolley_mesh = scene.merge_boxes('manual_sorting_trolley', trolley)
    load_mesh = [scene.box('manual_load', 0, 0, .88, 1.08, .68, 1.16, scene.CARTON)]   # cartons stacked in the cage
    for floor in floors:
        if floor not in FLOOR_ZONES:
            continue
        z = LG.LEVELS[floor - 1]
        parts = []
        for zone in FLOOR_ZONES[floor]:
            _, rect, (x, y) = ZONES[zone]
            if zone == 'cold':
                x0, y0, x1, y1 = rect
                opening = COLD_DOOR_WIDTH / 2
                walls = [(x0, y0, x1, y0), (x0, y1, x1, y1), (x0, y0, x0, y1),
                         (x1, y0, x1, COLD_DOOR_Y-opening), (x1, COLD_DOOR_Y+opening, x1, y1)]
                parts.extend(scene.line_box(edge, .12, 2.55, '.68 .80 .87 1') for edge in walls)
                parts.append(scene.line_box((x1, COLD_DOOR_Y-opening, x1, COLD_DOOR_Y+opening),
                                            .12, .35, '.68 .80 .87 1', 2.2))
            else:
                parts.extend(scene.spot_marks(rect))
                if zone == 'special':
                    rack = [part for part in scene.rack_parts() if part[6] not in (scene.TRAY, scene.CARTON)]
                    parts.extend(scene.place(rack, x, y-RACK_OFFSET, 0.))
            if zone in TROLLEY_ZONES.get(floor, ()):
                for sx, sy in slots(zone):
                    parts.extend(scene.spot_marks((sx-.46, sy-.65, sx+.46, sy+.65)))
        out.append(scene.model(f'manual_sorting_zones_{floor}', (0, 0, z, 0),
                               scene.merge_boxes(f'manual_sorting_zones{floor}', parts)))
        names = trolley_names(floor) + [f'manual_trolley_{floor}_pickup']
        for name in names:
            out.append(scene.model(name, hidden, trolley_mesh))
            out.append(scene.model(name.replace('manual_trolley_', 'manual_load_'), hidden, load_mesh))
        for name in LG.operator_pose(99000 + floor, 0, 0, 0):
            part = name.rsplit('_', 1)[1]
            mesh = scene.merge_boxes(f'manual_sorting_{part}',
                                     [scene.box(f'{part}{i}', *p) for i, p in enumerate(LG.WORKER_PARTS[part])])
            out.append(scene.model(name, hidden, mesh))
    return out


class ManualSorting:
    branch = BRANCH

    def __init__(self, controller, visible_floors=(2, 3)):
        self.k = controller
        self.floors = tuple(sorted(frozenset(visible_floors) & TROLLEY_ZONES.keys()))
        self.trips = {floor: 0 for floor in self.floors}

    def select(self, floor):
        """Hook of controller.carton_trip: no carton of the sorting flow is taken out (display-only flow)."""
        return None

    def start(self):
        return [asyncio.create_task(self.run(floor)) for floor in self.floors]

    async def run(self, floor):
        k = self.k
        z = LG.LEVELS[floor - 1]
        hide = (0., 0., HIDDEN_Z, 0.)
        worker = 99000 + floor
        start, _ = pickup(floor)
        pool = trolley_names(floor)
        # zone -> {place index: trolley}; oldest first in `order`
        parked = {zone: {} for zone in TROLLEY_ZONES[floor]}
        order = {zone: [] for zone in TROLLEY_ZONES[floor]}
        free = list(pool)
        initial = {}
        for zone in TROLLEY_ZONES[floor]:
            for i, (sx, sy) in enumerate(slots(zone)[:INITIAL_PER_ZONE]):
                name = free.pop(0)
                parked[zone][i] = name
                order[zone].append(i)
                initial[name] = (sx, sy, z, -math.pi/2)
        at_pickup = f'manual_trolley_{floor}_pickup'
        initial[at_pickup] = (*start, z, math.pi)
        spare = free                    # never shown: one per zone place kept free
        load = lambda t: t.replace('manual_trolley_', 'manual_load_')   # noqa: E731
        k.send({**{t: p for t, p in initial.items()}, **{load(t): p for t, p in initial.items()},
                **{t: hide for t in spare}, **{load(t): hide for t in spare}})
        state = {'worker': (start[0] + PUSH_BACK, start[1], math.pi)}

        def frame(trolley, x, y, yaw, loaded, swing=0.):
            wx, wy = x - PUSH_BACK*math.cos(yaw), y - PUSH_BACK*math.sin(yaw)
            out = {trolley: (x, y, z, yaw), load(trolley): (x, y, z, yaw) if loaded else hide,
                   **LG.operator_pose(worker, wx, wy, yaw, bend=.14, arm=1.04, swing=swing, z0=z)}
            return out

        async def push(trolley, path, loaded, heading):
            for (ax, ay), (bx, by) in zip(path, path[1:]):
                distance = math.hypot(bx-ax, by-ay)
                if distance < 1e-3:
                    continue
                yaw = math.atan2(by-ay, bx-ax)
                turn = math.remainder(yaw-heading, math.tau)
                if abs(turn) > .001:
                    h0 = heading
                    await k.engine.move(frame(trolley, ax, ay, yaw, loaded), duration=abs(turn)/1.6, exact=True,
                                        transform=lambda q: frame(trolley, ax, ay, h0+turn*q, loaded))
                steps = max(1, round(distance/.75))
                await k.engine.move(frame(trolley, bx, by, yaw, loaded), duration=distance/SPEED, exact=True,
                                    transform=lambda q: frame(trolley, ax+(bx-ax)*q, ay+(by-ay)*q, yaw, loaded,
                                                              .30*math.sin(math.tau*steps*q)))
                heading = yaw
            wx, wy = path[-1][0] - PUSH_BACK*math.cos(heading), path[-1][1] - PUSH_BACK*math.sin(heading)
            state['worker'] = (wx, wy, heading)
            return heading

        async def walk(points):
            """Worker alone (no trolley) along points."""
            x, y, yaw = state['worker']
            for bx, by in points:
                distance = math.hypot(bx-x, by-y)
                if distance < 1e-3:
                    continue
                yaw = math.atan2(by-y, bx-x)
                steps = max(1, round(distance/.6))
                ax, ay = x, y
                await k.engine.move(LG.operator_pose(worker, bx, by, yaw, z0=z), duration=distance/SPEED, exact=True,
                                    transform=lambda q: LG.operator_pose(worker, ax+(bx-ax)*q, ay+(by-ay)*q, yaw,
                                                                         swing=.30*math.sin(math.tau*steps*q), z0=z))
                x, y = bx, by
            state['worker'] = (x, y, yaw)

        k.send(LG.operator_pose(worker, *state['worker'], z0=z))
        zones = TROLLEY_ZONES[floor]
        n = 0
        next_trip = 60. * (floor - 1)
        while not k.STOP_REQUESTED:
            await k.engine.until(max(k.scheduler.time, next_trip))
            next_trip = k.scheduler.time + TRIP_INTERVAL_S
            zone = zones[n % len(zones)]
            n += 1
            place = next(i for i in range(SLOTS_PER_ZONE) if i not in parked[zone])
            dest = slots(zone)[place]
            # 1. Push the loaded trolley from the take-off into the free place of the zone.
            trolley = at_pickup
            h0 = k.poses[trolley][3]
            await walk([(start[0] - PUSH_BACK*math.cos(h0), start[1] - PUSH_BACK*math.sin(h0))])
            k.loose_event('MANUAL_TROLLEY_DEPARTED', floor=floor, zone=zone, trolley=trolley)
            path = route(floor, zone, dest)
            heading = await push(trolley, path, True, h0)
            k.loose_event('MANUAL_TROLLEY_PARKED', floor=floor, zone=zone, place=place, trolley=trolley)
            # the parked trolley keeps its name: the take-off gets the next spare / returned one
            parked[zone][place] = trolley
            order[zone].append(place)
            # 2. Take the oldest trolley of the zone (emptied there) back to the take-off.
            old = order[zone].pop(0)
            back = parked[zone].pop(old)
            bx, by = slots(zone)[old]
            # around the west end of the parking row (the worker stands north of the trolley just parked)
            behind_y = by - .6 - .45
            west_x = min(x for x, _ in slots(zone)) - .9
            await walk([(west_x, state['worker'][1]), (west_x, behind_y), (bx, behind_y)])
            k.send({load(back): hide})
            k.loose_event('MANUAL_TROLLEY_EMPTIED', floor=floor, zone=zone, place=old, trolley=back)
            back_path = list(route(floor, zone, (bx, by)))[::-1]
            await push(back, back_path, False, math.pi/2)
            k.loose_event('MANUAL_TROLLEY_RETURNED', floor=floor, zone=zone, trolley=back)
            # 3. Loaded again at the take-off; it is the next trolley to go.
            at_pickup = back
            self.trips[floor] += 1
            await walk([(start[0] + PUSH_BACK + .6, start[1] + 1.0)])
            await k.engine.until(k.scheduler.time + LOAD_S)
            k.send({load(back): (*start, z, k.poses[back][3])})
            k.loose_event('MANUAL_TROLLEY_LOADED', floor=floor, trolley=back)
