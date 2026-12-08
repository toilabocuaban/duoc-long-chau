"""One independent pallet forklift and one dedicated charger per unpack floor."""
import asyncio
import math


class PalletAGV:
    def __init__(self, controller, speed, duty_hours=8, charge_hours=3):
        self.k = controller
        self.speed = float(speed)
        self.duty_s = float(duty_hours) * 3600
        self.charge_s = float(charge_hours) * 3600
        self.locks = {f: asyncio.Lock() for f in controller.LG.floors()}
        self.pending = {(f, w): 0 for f in controller.LG.floors() for w in range(len(controller.LG.Z05_WORKERS))}
        self.work_s = {f: 0. for f in controller.LG.floors()}
        self.charging = {}          # floor -> planned end of a charge running inside the shift
        self.records = []

    def name(self, floor):
        return f'z05_forklift_{floor}'

    def home(self, floor):
        # Parks in the former unpack zone beside the output gates, on its north-south lane (x -2.95), clear of the
        # buffer columns beside the U2 stations (four_floor_scene.Z05_FORKLIFT_HOME).
        x, y = self.k.LG.FF.Z05_FORKLIFT_HOME
        return (x, y, self.k.LG.LEVELS[floor - 1], 0.)

    async def move(self, floor, destination, loads=None, z_start=None, z_end=None, cleared=None):
        k = self.k
        name = self.name(floor)
        home = self.home(floor)
        k.poses.setdefault(name, home)
        start = k.poses[name]
        pts = [(-2.95, start[1]), (-2.95, destination[1]), destination]
        total = sum(math.dist(a, b) for a, b in zip([start[:2]] + pts, pts))
        traveled = 0.
        for target in pts:
            origin = k.poses[name]
            distance = math.dist(origin[:2], target)
            if distance < 1e-6:
                continue
            yaw = math.atan2(target[1] - origin[1], target[0] - origin[0])
            def frame(q, origin=origin, target=target, distance=distance, traveled=traveled, yaw=yaw):
                x = origin[0] + (target[0] - origin[0]) * q
                y = origin[1] + (target[1] - origin[1]) * q
                result = {name: (x, y, home[2], yaw)}
                if loads:
                    ratio = (traveled + distance * q) / max(total, 1e-9)
                    result.update(loads(x, y, z_start + (z_end - z_start) * ratio))
                return result
            t0 = k.scheduler.time
            await k.engine.move(frame(1), duration=distance / self.speed, transform=frame, exact=True)
            self.work_s[floor] += k.scheduler.time - t0
            traveled += distance
            if cleared and target == pts[0]:
                cleared()

    async def transfer(self, floor, from_xy, to_xy, load_poses_fn=None, z_load_start=None,
                       z_load_end=None, return_home=True, on_cleared_from=None):
        k = self.k
        z = self.home(floor)[2]
        za = z if z_load_start is None else z_load_start
        zb = z if z_load_end is None else z_load_end
        await self.move(floor, from_xy)
        if load_poses_fn:
            await k.engine.move(load_poses_fn(*from_xy, za), duration=.25, exact=True)
        await self.move(floor, to_xy, load_poses_fn, za, zb, on_cleared_from)
        if load_poses_fn:
            await k.engine.move(load_poses_fn(*to_xy, zb), duration=.25, exact=True)
        if return_home:
            await self.return_home(floor)

    async def return_home(self, floor):
        await self.move(floor, self.home(floor)[:2])

    def resource(self, period):
        def seconds(kind):
            return sum(max(0., min(period, x['end_s']) - max(0., x['start_s']))
                       for x in self.records if x['kind'] == kind)
        count = len(self.locks)
        busy = 100 * seconds('task') / max(1., count * period)
        charge = 100 * seconds('charge') / max(1., count * period)
        return {'module': 'Vận chuyển', 'ten': 'AGV Forklift khu unpack', 'so_luong': count,
                'lam_viec': busy, 'cho': charge, 'ranh': max(0., 100-busy-charge), 'sac': charge}

    def shift_end_recharge(self):
        """One shift a day: every forklift charges overnight and starts the next shift at 100%. Returns the planned
        ends of charges still running, so the controller can end them now."""
        for f in self.work_s:
            self.work_s[f] = 0.
        return list(self.charging.values())

    async def run(self, floor, coro):
        k = self.k
        try:
            # Dedicated charger shares the parking bay. Only this floor's AGV is stopped.
            if self.work_s[floor] >= .8 * self.duty_s:
                await self.return_home(floor)
                t0 = k.scheduler.time
                k.loose_event('Z05_FORKLIFT_CHARGING_START', floor=floor, agv=self.name(floor))
                self.charging[floor] = t0 + self.charge_s
                try:
                    await k.engine.until(self.charging[floor])
                finally:
                    self.charging.pop(floor, None)
                self.records.append({'floor': floor, 'kind': 'charge', 'start_s': t0, 'end_s': k.scheduler.time})
                self.work_s[floor] = 0.
                k.loose_event('Z05_FORKLIFT_CHARGING_END', floor=floor, agv=self.name(floor))
            t0 = k.scheduler.time
            k.loose_event('Z05_FORKLIFT_TASK_START', floor=floor, agv=self.name(floor))
            record = {'floor': floor, 'kind': 'task', 'start_s': t0, 'end_s': t0, 'completed': False}
            self.records.append(record)
            try:
                result = await coro
                record['completed'] = True
            finally:
                record['end_s'] = k.scheduler.time
            k.loose_event('Z05_FORKLIFT_TASK_END', floor=floor, agv=self.name(floor))
            return result
        finally:
            # The caller creates its coroutine before charging; close it if charging is cancelled.
            coro.close()
