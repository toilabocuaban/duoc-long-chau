"""Module 4 - Vận chuyển (4-floor building: AGV routes a-f, Zone 05, U1 / U2 unpack, P1 picking & packing), run on its own.

The processes are NOT re-implemented here: controller.py of the factory model is loaded as a library and its own code runs
unchanged (same coordinates, AGV path network + time-window traffic, battery rules, worker cycles):
  carton_trip (U1 part) / u1_*_cycle      U1 worker unpacks a carton into the tote rack; AGV swaps rack (c, d) and trolley (a, b)
  _z05_pull_from_gate / z05_unpack_pallet Zone 05 pulls the warehouse pallet off the floor gate and unpacks it
  z05_worker_loop / u2_carton_trip        Zone 05 workers bring cartons to U2; U2 unpacks; AGV swaps rack (c, d) and trolley (a, b)
  p1_station_loop                         P1 picking & packing; AGV brings goods racks (e) and trolleys of empty cartons (f)
Only the hand-over points to the neighbour modules are replaced:
  Module 3 (Sorting) -> a carton appears at the head of its sorting branch (no belt travel)
  Module 2 (Kho)     -> a warehouse pallet is put on the floor gate; a return pallet pushed into the gate is taken away
                        after a fixed time (no output lift / shuttle)
See QUY_TAC_VAN_CHUYEN.md.

  python3 run_van_chuyen.py [--days N] [--set key=value ...]      fast run + Excel report
  python3 run_van_chuyen.py --view                                 drive the 3D scene (van_chuyen.sdf must be open in Gazebo)
"""
import argparse
import asyncio
import io
import json
import math
import sys
import time
from collections import defaultdict
from contextlib import redirect_stdout
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(HERE.parent))
from report_common import HOUR, stats  # noqa: E402

DEFAULT_CONFIG = HERE / 'van_chuyen_config.json'
# AGV mission codes of controller.py -> routes a-f of the module definition
ROUTES = {
    'UNP-U1T': ('a+b', 'U1', 'Trolley: thùng rỗng U1 → Khu 06 tập kết (b), trolley trống → trạm U1 (a)'),
    'UNP-U2T': ('a+b', 'U2', 'Trolley: thùng rỗng U2 → Khu 06 tập kết (b), trolley trống → trạm U2 (a)'),
    'UNP-U1R': ('c+d', 'U1', 'Rack: tote đầy U1 → Kho 04 lưu trữ (d), rack tote trống → trạm U1 (c)'),
    'UNP-U2R': ('c+d', 'U2', 'Rack: tote đầy U2 → Kho 04 lưu trữ (d), rack tote trống → trạm U2 (c)'),
    'PK-P1R': ('e', 'P1', 'Rack: rack trống P1 → Kho 04, rack tote có hàng → bàn picking (e)'),
    'PK-P1T': ('f', 'P1', 'Trolley: trolley trống P1 → Khu 06, trolley thùng rỗng → bàn picking (f)'),
    # p1_rack_visits_per_floor_per_shift: replaces PK-P1R
    'PK-P1V': ('e', 'P1', 'Rack: rack có hàng Kho 04 → bàn picking, AGV chờ dưới gầm khi pick, rack về ô cũ (e)'),
}


def load_config(path=DEFAULT_CONFIG, overrides=None):
    module = {k: v for k, v in json.loads(Path(path).read_text(encoding='utf-8')).items() if not k.startswith('_')}
    module.update(overrides or {})
    for key in ('days', 'cycle_duration_s'):
        if float(module[key]) <= 0:
            raise ValueError(f'{key} must be > 0')
    for key in ('units_per_carton', 'storage_out_units_per_day', 'units_per_pack_carton'):
        value = module.get(key)
        if value is not None and (float(value) < 1 or float(value) != int(value)):
            raise ValueError(f'{key} must be a whole number >= 1 or null')
    if module.get('units_per_pack_carton'):
        if float(module.get('p1_pack_unit_s') or 0) <= 0:
            raise ValueError('p1_pack_unit_s must be > 0')
        if float(module.get('p1_carton_handle_s') or 0) < 0:
            raise ValueError('p1_carton_handle_s must be >= 0')
    if float(module['step_dt']) < 0.25:
        raise ValueError('step_dt must be >= 0.25 (worker cycles are timed, not animated)')
    return module


def requests_per_shift(p):
    full, every = int(p['outbound_full_per_shift']), int(p['partial_every'])
    return int(round(full * every / (every - 1))) if every > 1 else full


def units_per_carton(p):
    return int(p.get('units_per_carton') or 1)


def units_per_pack_carton(p):
    return int(p.get('units_per_pack_carton') or units_per_carton(p))


def storage_flow(p, K, days, S):
    """Units into and out of the storage area (Kho 04), counted separately from completed AGV rack missions:
    in = full tote racks from U1 / U2 (route d), out = loaded racks taken to the P1 picking desks (route e)."""
    n = units_per_carton(p)

    def side(prefixes):
        per_rack = {'UNP-U1R': K.U1_PER_RACK, 'UNP-U2R': K.U2_PER_RACK, 'PK-P1R': K.P1_PER_RACK}
        racks, units = [0] * days, [0] * days
        for t in K.tracker.agv_tasks:
            prefix = next((x for x in prefixes if str(t['task_code']).startswith(x + '-')), None)
            if prefix and t.get('end_s') is not None and t['end_s'] < days * S:
                d = int(t['end_s'] // S)
                racks[d] += 1
                units[d] += t['units'] if prefix == 'PK-P1V' else per_rack[prefix] * n   # visit: units picked
        return {'rack': racks, 'lo': units}

    stations = len(K.LG.floors()) * len(K.LG.P1_STATIONS)
    return {'lo_moi_thung': n, 'muc_tieu_ra_ngay': p.get('storage_out_units_per_day'), 'lo_moi_rack_ra': K.P1_PER_RACK * n,
            'so_ban_picking': stations, 'vao': side(('UNP-U1R', 'UNP-U2R')), 'ra': side(('PK-P1R', 'PK-P1V'))}


def load_controller(p, view=False):
    """Import controller.py: headless fast run, or real-time run that drives the Gazebo scene (view)."""
    dur = str(float(p['days']) * float(p['cycle_duration_s']))
    if view:
        sys.argv = ['controller.py', '--continuous', '--duration', dur]
    else:
        sys.argv = ['controller.py', '--fast', '--no-gz', '--continuous', '--step-dt', str(float(p['step_dt'])), '--duration', dur]
    import bo_tri
    bo_tri.apply(p)   # AGVs per floor, Zone 05 workers / pallet spots: fixed when controller is imported
    with redirect_stdout(io.StringIO()):
        import controller as K
    K.C.update({k: v for k, v in p.items() if k in K.C})
    K.C['cycle_duration_s'] = float(p['cycle_duration_s'])
    K.C['last_order_before_end_s'] = p.get('last_order_before_end_s')   # P1 demand window (controller.p1_operator_cycle)
    K.C['units_per_carton'] = p.get('units_per_carton')
    target = p.get('storage_out_units_per_day')
    for key in ('u1_workers_per_station', 'u2_workers_per_station', 'p1_workers_per_station'):   # controller operator cycles
        K.C[key] = int(p.get(key) or 1)
    for key in ('units_per_pack_carton', 'p1_pack_unit_s', 'p1_carton_handle_s',
                'storage_out_units_per_day', 'p1_rack_visits_per_floor_per_shift',   # P1 goods-to-person visits
                'p1_racks_called_ahead', 'p1_rack_swap_in_s', 'p1_trolley_never_blocks'):
        K.C[key] = p.get(key)
    if target:   # daily units to take from the storage area -> packing cartons per picking desk
        stations = len(K.LG.floors()) * len(K.LG.P1_STATIONS)
        p['p1_cartons_per_station_per_shift'] = math.ceil(target / units_per_pack_carton(p) / stations)
    K.C['p1_cartons_per_station_per_shift'] = p.get('p1_cartons_per_station_per_shift')   # paced in controller.p1_operator_cycle
    if view:
        K.C['speed_multiplier'] = float(p['view_speed_multiplier'])
    # Rack capacity scenario (fast run only: the 3D scene has medicine-box models for the config.json capacity).
    for key, attr in (('u1_cartons_per_rack', 'U1_PER_RACK'), ('u2_cartons_per_rack', 'U2_PER_RACK')):
        if p.get(key) and not view:
            setattr(K, attr, max(1, int(p[key])))
    K.Z05_PARTIAL_CARTONS = int(p['z05_partial_unpack_cartons'])
    K.Z05_PARTIAL_EVERY = int(p['partial_every'])
    K._WORKER_RNG.seed(int(p['seed']))
    K.print = lambda *a, **kw: None
    K._write_event = lambda record: None
    K.events = []
    return K


class TransportModule:
    def __init__(self, p, view=False):
        self.p = p
        self.view = view
        self.K = load_controller(p, view)
        self.S = float(p['cycle_duration_s'])
        self.days = int(p['days'])
        self.period = self.days * self.S
        self.u1 = []             # one per carton reaching a sorting branch head
        self._u1_open = {}       # carton name -> index in self.u1 while the carton is at U1
        self.requests = {}       # warehouse pallets for Zone 05
        self.returns = {}        # pallets pushed back into the gate (partial + odd)
        self.samples = []
        self.tasks = []
        self.p1_done = defaultdict(int)

    def spawn(self, coro):
        t = asyncio.get_running_loop().create_task(coro)
        self.K.background_tasks.append(t)
        return t

    def now(self):
        return self.K.scheduler.time

    # ---------------------------------------------------------------- set-up (mirrors the 4-floor part of controller.main)
    def setup(self):
        K, LG = self.K, self.K.LG
        K.STOP_REQUESTED = False
        K._z05_pallet_seq = 0
        K._AGV_DUTY_START.clear()
        K._AGV_CHARGE_UNTIL.clear()
        K._AGV_CHARGE_HOURS.clear()
        for k in K.Z05_JACK_PENDING:
            K.Z05_JACK_PENDING[k] = 0
        p1_mpc = int(K.C.get('p1_med_boxes_per_carton', LG.U1_MED_PER_CARTON))
        for f in LG.floors():
            for agv_k, home_br in enumerate(LG.U1_AGV_HOME_BRANCHES):
                bx, u1_y, z0, _ = LG.u1_rack_pose(f, home_br)
                K.poses[f'u1_agv_{f}_{agv_k}'] = (bx, u1_y, z0, math.pi / 2)
            for b in range(len(LG.BRANCHES)):
                bx, u1_y, z0, _ = LG.u1_rack_pose(f, b)
                K.poses[f'u1_rack_{f}_{b}_0'] = (bx, u1_y, z0, 0.)
                K.poses[f'u1_trolley_{f}_{b}'] = LG.u1_trolley_pose(f, b)
                for r_idx in range(1, LG.U1_RACKS_PER_BRANCH):
                    cell = LG.U1_BRANCH_CELLS[b][r_idx]
                    K.poses[f'u1_rack_{f}_{b}_{r_idx}'] = (cell['x'], cell['y'], z0, cell.get('yaw', 0.))
            for z_idx in range(len(LG.Z05_WORKERS)):
                K.poses[f'z05_jack_{f}_{z_idx}'] = LG.z05_jack_home(f, z_idx)
            for agv_k, home_u2 in enumerate(LG.U2_AGV_HOME_STATIONS):
                rx, ry, z0, _ = LG.u2_rack_pose(f, home_u2)
                K.poses[f'u2_agv_{f}_{agv_k}'] = (rx, ry, z0, 0.)
            for u2_idx in range(len(LG.U2_WORKERS)):
                rx, ry, z0, ryaw = LG.u2_rack_pose(f, u2_idx)
                K.poses[f'u2_rack_{f}_{u2_idx}_0'] = (rx, ry, z0, ryaw)
                K.poses[f'u2_trolley_{f}_{u2_idx}'] = LG.u2_trolley_pose(f, u2_idx)
                for r_idx in range(1, LG.U2_RACKS_PER_STATION):
                    cell = LG.U2_STATION_CELLS[u2_idx][r_idx]
                    K.poses[f'u2_rack_{f}_{u2_idx}_{r_idx}'] = (cell['x'], cell['y'], z0, cell.get('yaw', 0.))
            for agv_k, home_st in enumerate(LG.P1_AGV_HOME_STATIONS):
                rx, ry, z0, _ = LG.p1_rack_pose(f, home_st)
                K.poses[f'p1_agv_{f}_{agv_k}'] = (rx, ry, z0, -math.pi / 2 if home_st < 7 else 0.)
            for st_idx in range(len(LG.P1_STATIONS)):
                rx, ry, z0, ryaw = LG.p1_rack_pose(f, st_idx)
                K.poses[f'p1_rack_{f}_{st_idx}_0'] = (rx, ry, z0, ryaw)
                t_pose = LG.p1_trolley_pose(f, st_idx)
                K.poses[f'p1_trolley_{f}_{st_idx}'] = t_pose
                for c_idx in range(K.P1_CARTON_MODELS):
                    K.poses[f'p1_carton_{f}_{st_idx}_{c_idx}'] = LG.trolley_carton_pose(t_pose, c_idx)
                for m in range(max(1, K.P1_PER_RACK) * p1_mpc):
                    K.poses[f'p1_med_{f}_{st_idx}_{m}'] = LG.u1_med_on_rack((rx, ry, z0, ryaw), 1 if p1_mpc == 1 else m % p1_mpc, m // p1_mpc)
                for r_idx in range(1, LG.P1_RACKS_PER_STATION):
                    cell = LG.P1_STATION_CELLS[st_idx][r_idx]
                    K.poses[f'p1_rack_{f}_{st_idx}_{r_idx}'] = (cell['x'], cell['y'], z0, cell.get('yaw', 0.))
                for r_idx in range(LG.P1_RACKS_PER_STATION, 3):
                    K.poses[f'p1_rack_{f}_{st_idx}_{r_idx}'] = (rx, ry, -5., ryaw)
            for k_idx, cell in enumerate(LG.FF.K04_MOVABLE_STOCK_CELLS):
                K.poses[f'k04_stock_{f}_{k_idx}'] = (cell['x'], cell['y'], LG.LEVELS[f - 1], cell.get('yaw', 0.))
        K._init_agv_positions()
        # pooled objects start hidden (same pools as controller.main)
        spot0 = K.LOOSE_SPOTS[0] if K.LOOSE_SPOTS else (0., 0., 0.)
        hidden = {f'carton_{i}': (spot0[0], spot0[1], -5, 0) for i in range(K.LOOSE_CARTON_POOL)}
        hidden.update({f'z05_ret_deck_{r}': (spot0[0], spot0[1], -5, 0) for r in range(8)})
        u1_med = max(1, K.U1_PER_RACK) * int(K.C.get('u1_med_boxes_per_carton', LG.U1_MED_PER_CARTON))
        u2_med = max(1, K.U2_PER_RACK) * int(K.C.get('u2_med_boxes_per_carton', LG.U1_MED_PER_CARTON))
        workers = {}
        for f in LG.floors():
            for b in range(len(LG.BRANCHES)):
                bx, u1_y, _, _ = LG.u1_rack_pose(f, b)
                for r_idx in range(LG.U1_RACKS_PER_BRANCH):
                    for m in range(u1_med):
                        hidden[f'u1_med_{f}_{b}_{r_idx}_{m}'] = (bx, u1_y, -5, 0)
                workers.update(LG.operator_pose(LG.u1_worker_id(f, b), *LG.u1_station(f, b)[:3], z0=LG.u1_station(f, b)[3]))
            for z_idx in range(len(LG.Z05_WORKERS)):
                wx, wy, wyaw, wz = LG.z05_station(f, z_idx)
                hidden[f'z05_deck_{f}_{z_idx}'] = (wx, wy, -5, 0)
                workers.update(LG.operator_pose(LG.z05_worker_id(f, z_idx), wx, wy, wyaw, z0=wz))
            w0x, w0y, _, _ = LG.z05_station(f, 0)
            for c_idx in range(K.Z05_CARTON_POOL):
                hidden[f'z05_carton_{f}_{c_idx}'] = (w0x, w0y, -5, 0)
            for u2_idx in range(len(LG.U2_WORKERS)):
                rx, ry, _, _ = LG.u2_rack_pose(f, u2_idx)
                for r_idx in range(LG.U2_RACKS_PER_STATION):
                    for m in range(u2_med):
                        hidden[f'u2_med_{f}_{u2_idx}_{r_idx}_{m}'] = (rx, ry, -5, 0)
                wx, wy, wyaw, wz = LG.u2_station(f, u2_idx)
                workers.update(LG.operator_pose(LG.u2_worker_id(f, u2_idx), wx, wy, wyaw, z0=wz))
            for st_idx in range(len(LG.P1_STATIONS)):
                wx, wy, wyaw, wz = LG.p1_station(f, st_idx)
                workers.update(LG.operator_pose(LG.p1_worker_id(f, st_idx), wx, wy, wyaw, z0=wz))
        use_barcode = K.C.get('inbound_classification') == 'barcode' and bool(K.LOOSE_SPOTS)
        pallets = [f'pallet_{j}' for j in range(K.C['jobs']) if not use_barcode or K.inbound_classification(j) == 'even']
        pallets += [f'pallet_pool_{i}' for i in range(int(K.C.get('continuous_extra_pallets', 0)))]
        hidden.update({name: (0.0, -17.0, -5.0, 0.0) for name in pallets})
        K.poses.update(hidden)
        K.poses.update(workers)
        K.last_tx_poses.update(hidden)
        K.last_tx_poses.update(workers)
        for q in (K.FREE_CARTONS, K.FREE_RET_DECKS, K.FREE_EVEN_PALLETS, *K.FREE_Z05_CARTONS.values()):
            while not q.empty():
                q.get_nowait()
        # The 3D scene holds fewer carton models (view_carton_pool); the pool grows with unseen names if ever exhausted.
        for i in range(min(K.LOOSE_CARTON_POOL, int(self.p.get('view_carton_pool', 10**9))) if self.view else K.LOOSE_CARTON_POOL):
            K.FREE_CARTONS.put_nowait(f'carton_{i}')
        for r in range(8):
            K.FREE_RET_DECKS.put_nowait(f'z05_ret_deck_{r}')
        for f in LG.floors():
            for c_idx in range(K.Z05_CARTON_POOL):
                K.FREE_Z05_CARTONS[f].put_nowait(f'z05_carton_{f}_{c_idx}')
        for name in pallets:
            K.FREE_EVEN_PALLETS.put_nowait(name)
        K.p1_running = True

    # ---------------------------------------------------------------- hand-over hooks
    def install_hooks(self):
        K, LG, mod, p = self.K, self.K.LG, self, self.p
        tx = self.view
        original_event = K.loose_event

        def loose_event(state, **extra):
            name = extra.get('carton')
            if state == 'WORKER_OPEN_CARTON' and name in mod._u1_open:
                mod.u1[mod._u1_open[name]]['open_s'] = mod.now()
            elif state == 'CARTON_PLACED_ON_RACK' and name in mod._u1_open:
                mod.u1[mod._u1_open.pop(name)]['done_s'] = mod.now()
            elif state == 'P1_PACKED_CARTON_COMPLETED':
                mod.p1_done[(extra['floor'], extra['p1_station'])] += 1
            original_event(state, **extra)

        async def follow_path(name, pts, speed):
            """Module 3 hand-over: the carton is already at the head of its sorting branch."""
            x, y, z = pts[-1][:3]
            K.send({name: (x, y, z, 0.)}, transmit=tx)

        async def return_to_gate(floor, zone, spot_xy, spot_idx, pallet_model, deck, leftover_items, job, level, sid, lane):
            """controller._z05_return_partial_pallet up to the hand-over: phase 1 (spot -> staging) and the push into the
            gate are the original code; the output lift / shuttle part (Module 2) is replaced by a fixed take-away time."""
            fl0 = floor - 1
            z0 = LG.LEVELS[fl0]
            oz = z0 + .3
            out = K.LAYOUT.data['ports']['out'][zone]
            gx, gy = out['gate']
            stage_xy = (-2.10, gy + (-1.35 if zone == 0 else 1.35))
            offsets = [(c, q[0] - spot_xy[0], q[1] - spot_xy[1], q[2] - z0) for c, q in leftover_items]
            rec = mod.returns.setdefault(job, {})
            rec.update(floor=floor, port=zone + 1, cartons=len(leftover_items),
                       start_s=mod.now())

            def load_fn(px, py, lz, d=deck):
                out_p = {d: (px, py, lz, 0.)}
                for c, dx, dy, dz in offsets:
                    out_p[c] = (px + dx, py + dy, lz + dz, 0.)
                return out_p

            async def notify():
                async with K._z05_jack_cond():
                    K._z05_jack_cond().notify_all()

            w = await K._pick_z05_worker(floor, zone)
            K.Z05_JACK_PENDING[(floor, w)] += 1
            try:
                async with K.Z05_WORKER_LOCKS[(floor, w)]:
                    await K._run_busy_worker(LG.z05_worker_id(floor, w), f'z05_{floor}_{w}',
                                             K._z05_jack_transfer(floor, w, spot_xy, stage_xy, load_poses_fn=load_fn, z_load_start=z0,
                                                                  z_load_end=z0, return_home=True))
            finally:
                K.Z05_JACK_PENDING[(floor, w)] = max(0, K.Z05_JACK_PENDING[(floor, w)] - 1)
                await notify()
            if spot_idx is not None:
                await K._release_z05_spot(floor, zone, spot_idx)
            rec['staged_s'] = mod.now()
            gate_lock = K.out_gate_locks[(zone, fl0)]
            await gate_lock.acquire()
            rec['gate_free_s'] = mod.now()
            ret_deck = None
            try:
                w = await K._pick_z05_worker(floor, zone)
                K.Z05_JACK_PENDING[(floor, w)] += 1
                handed = False
                try:
                    async with K.Z05_WORKER_LOCKS[(floor, w)]:
                        await K._run_busy_worker(LG.z05_worker_id(floor, w), f'z05_{floor}_{w}',
                                                 K._z05_jack_transfer(floor, w, stage_xy, (gx, gy), load_poses_fn=load_fn, z_load_start=z0,
                                                                      z_load_end=oz, return_home=False))
                        ret_deck = await K.FREE_RET_DECKS.get()
                        K.send({deck: (spot_xy[0], spot_xy[1], -5, 0), **load_fn(gx, gy, oz, ret_deck)}, transmit=tx)

                    async def jack_home(w=w):
                        try:
                            async with K.Z05_WORKER_LOCKS[(floor, w)]:
                                await K._run_busy_worker(LG.z05_worker_id(floor, w), f'z05_{floor}_{w}', K._z05_return_jack_home(floor, w, gy))
                        finally:
                            K.Z05_JACK_PENDING[(floor, w)] = max(0, K.Z05_JACK_PENDING[(floor, w)] - 1)
                            await notify()
                    mod.spawn(jack_home())
                    handed = True
                finally:
                    if not handed:
                        K.Z05_JACK_PENDING[(floor, w)] = max(0, K.Z05_JACK_PENDING[(floor, w)] - 1)
                        await notify()
                rec['at_gate_s'] = mod.now()
                await K.engine.until(mod.now() + float(p['return_gate_takeaway_s']))   # Module 2: output lift takes it
            finally:
                gate_lock.release()
                hide = {c: (gx, gy, -5, 0) for c, _ in leftover_items}
                hide[pallet_model] = (gx, gy, -5, 0)
                if ret_deck is not None:
                    hide[ret_deck] = (gx, gy, -5, 0)
                    K.FREE_RET_DECKS.put_nowait(ret_deck)
                K.send(hide, transmit=tx)
                for c, _ in leftover_items:
                    K.FREE_Z05_CARTONS[floor].put_nowait(c)
                K.FREE_EVEN_PALLETS.put_nowait(pallet_model)   # the pallet has left this module
            rec['handed_s'] = mod.now()
            K.loose_event('M4_RETURN_HANDED_TO_WAREHOUSE', job=job, floor=floor, zone=zone)

        K.loose_event = loose_event
        K.follow_path = follow_path
        K._z05_return_partial_pallet = return_to_gate

        if self.view:
            original_flush = K._flush_tx
            floor = int(p.get('view_floor') or 0)
            levels = list(LG.LEVELS) + [LG.LEVELS[-1] + 100.0]
            band = (levels[floor - 1] - .5, levels[floor] - .5) if floor else None
            shared = ('carton_', 'pallet_', 'z05_ret_deck_')

            def flush(batch):
                """The module scene holds only the 4-floor building (or one floor of it): drop poses of models that are
                not in the scene, and hide objects shared by all floors while they are on another floor."""
                if not K.ENTITY_IDS:
                    K._load_entity_ids()
                out = {}
                for n, v in batch.items():
                    if n not in K.ENTITY_IDS:
                        continue
                    if band and n.startswith(shared) and v[2] > -1 and not band[0] <= v[2] < band[1]:
                        v = (v[0], v[1], -5.0) + tuple(v[3:])
                    out[n] = v
                return original_flush(out)
            K._flush_tx = flush

    # ---------------------------------------------------------------- inputs
    async def loose_cartons(self):
        """Module 3 output: cartons reach the sorting branch heads evenly; floor k mod 4, branch round robin per floor."""
        K, LG = self.K, self.K.LG
        n = int(self.p['loose_cartons_per_shift'])
        if n <= 0:
            return
        interval = (self.S - float(self.p.get('last_order_before_end_s') or 0)) / n
        floors = LG.floors()
        per_floor = defaultdict(int)
        k = 0
        for day in range(self.days):
            for j in range(n):
                t = day * self.S + j * interval
                await K.engine.until(t)
                if K.STOP_REQUESTED:
                    return
                dest = floors[k % len(floors)]
                branch = per_floor[dest]
                per_floor[dest] += 1
                k += 1
                name = K._alloc_loose_cartons(1)[0]
                self._u1_open[name] = len(self.u1)
                self.u1.append({'t': t, 'floor': dest, 'branch': branch % len(LG.BRANCHES) + 1})
                self.spawn(K.carton_trip(name, dest, branch))

    async def warehouse_pallets(self):
        """Module 2 output: outbound orders evenly over the shift, alternating the two output lifts."""
        K = self.K
        n = requests_per_shift(self.p)
        every = int(self.p['partial_every'])
        interval = (self.S - float(self.p.get('last_order_before_end_s') or 0)) / n
        r = 0
        for day in range(self.days):
            for j in range(n):
                t = day * self.S + j * interval
                await K.engine.until(t)
                if K.STOP_REQUESTED:
                    return
                partial = every > 1 and r % every == 2 % every
                self.spawn(self.deliver_pallet(r, t, r % 2, partial))
                r += 1

    async def deliver_pallet(self, r, t, port, partial):
        """Put the pallet of order r on the gate of the floor that controller._claim_z05_spot chooses, then the original
        Zone 05 code pulls it off the gate and unpacks it."""
        K = self.K
        rec = {'id': r, 't': t, 'port': port + 1, 'partial': partial}
        self.requests[r] = rec
        claimed = await K._claim_z05_spot(port)
        if claimed is None or K.STOP_REQUESTED:
            return
        floor, sx = claimed
        rec.update(floor=floor, spot=sx + 1, spot_s=self.now())
        fl0 = floor - 1
        gate_lock = K.out_gate_locks[(port, fl0)]
        await gate_lock.acquire()
        state = {'held': True}

        def release():
            if state['held']:
                state['held'] = False
                gate_lock.release()
                rec['cleared_s'] = self.now()
        try:
            pallet = await K.FREE_EVEN_PALLETS.get()
            gx, gy = K.LAYOUT.data['ports']['out'][port]['gate']
            oz = K.C['output_levels'][fl0] + .3
            K.send({pallet: (gx, gy, oz, 0.)}, transmit=self.view)
            rec['gate_s'] = self.now()
            K.event(r, 'PALLET_EXIT_GATE', floor=floor)
            spot = K.UNPACK_SPOTS[port][sx]
            await K._z05_pull_from_gate(floor, port, (gx, gy), spot, pallet, r, on_gate_cleared=release)
            rec['at_spot_s'] = self.now()
            self.spawn(K.z05_unpack_pallet(floor, port, spot, pallet, r, spot_idx=sx, level=0, sid='M4', lane=port,
                                           is_partial_override=partial))
        finally:
            release()

    async def sampler(self):
        K = self.K
        while not K.STOP_REQUESTED:
            u1_wait = sum(1 for i in self._u1_open.values() if 'open_s' not in self.u1[i])
            z05_wait = sum(1 for x in self.requests.values() if 'gate_s' not in x)
            spots = sum(1 for v in K.Z05_SPOT_BUSY.values() if v)
            u2_q = sum(sum(fst['u2_queued'].values()) for fst in K.Z05_FLOOR_STATE.values())
            self.samples.append((self.now(), u1_wait, z05_wait, spots, u2_q))
            await K.engine.until(self.now() + 60.0)

    async def shift_end_recharge(self):
        """Same overnight rule as controller.main: every AGV starts the shift fully charged."""
        K = self.K
        for d in range(1, self.days):
            await K.engine.until(d * self.S)
            if K.STOP_REQUESTED:
                return
            t = self.now()
            untils = list(K._AGV_CHARGE_UNTIL.values())
            K._AGV_CHARGE_UNTIL.clear()
            K._AGV_CHARGE_HOURS.clear()
            for aid in list(K._AGV_DUTY_START):
                K._AGV_DUTY_START[aid] = t
            K.tracker.shift_end_recharge(t)
            if untils:
                K.engine.release_waiters_at(untils)
            # Stations waiting for an AGV that was charging must be told it is free again (as in controller.main).
            for pool in (*K.U1_AGV_POOLS.values(), *K.U2_AGV_POOLS.values(), *K.P1_AGV_POOLS.values()):
                pool.wake_all()

    async def progress(self):
        K = self.K
        t0 = time.monotonic()
        step = 1 if not self.view else 1 / 8
        h = step
        while h <= self.days + 1e-9:
            await K.engine.until(h * self.S)
            if K.STOP_REQUESTED:
                return
            label = f'ngày {h:g}/{self.days}' if not self.view else f'giờ {h * self.S / 3600:g}'
            print(f'  xong {label} sau {time.monotonic() - t0:.0f} giây máy', flush=True)
            h += step

    async def wait_for_gazebo(self):
        K = self.K
        for _ in range(120):
            try:
                K._load_entity_ids()
            except Exception:  # noqa: BLE001
                pass
            if K.ENTITY_IDS:
                print(f'  Gazebo sẵn sàng: {len(K.ENTITY_IDS)} model', flush=True)
                return
            await asyncio.sleep(1.0)
        raise RuntimeError('Không kết nối được Gazebo (world warehouse, partition module_van_chuyen)')

    # ---------------------------------------------------------------- run
    async def run(self):
        K = self.K
        self.setup()
        self.install_hooks()
        if self.view:
            await self.wait_for_gazebo()
            K.last_tx_poses.clear()                              # force the initial state of every model in the scene
            K._flush_tx({n: v for n, v in K.poses.items()})
        ticker = asyncio.create_task(K.engine.run())
        procs = [self.loose_cartons(), self.warehouse_pallets(), self.sampler(), self.shift_end_recharge(), self.progress(),
                 *(K.p1_station_loop(f, s) for f in K.LG.floors() for s in range(len(K.LG.P1_STATIONS)))]
        if self.view:
            procs.append(K.station_workers_ambient_loop())
        self.tasks = [asyncio.create_task(c) for c in procs]
        try:
            stopper = asyncio.create_task(K.engine.until(self.period))
            watch = {stopper, ticker, *self.tasks}
            while stopper in watch and ticker in watch:
                done, _ = await asyncio.wait(watch, return_when=asyncio.FIRST_COMPLETED)
                for t in done:
                    watch.discard(t)
                    if t is not stopper and not t.cancelled() and t.exception() is not None:
                        raise t.exception()
        finally:
            K.STOP_REQUESTED = True
            K.p1_running = False

            async def until_after_stop(when):
                raise asyncio.CancelledError()   # see run_kho.py: loops must not spin once the clock is stopped
            K.engine.until = until_after_stop
            K.engine.running = False
            K.engine.wake_waiters()
            pending = [t for t in [*self.tasks, *K.background_tasks, ticker] if not t.done()]
            for t in pending:
                t.cancel()
            if pending:
                await asyncio.wait(pending, timeout=2.0)
        K.tracker.finalize(min(self.now(), self.period), 'Kết thúc kỳ đánh giá Module 4')


# ---------------------------------------------------------------- KPI summary
def summarize(m, wall_s):
    K, p, S, period = m.K, m.p, m.S, m.period
    LG = K.LG
    floors = LG.floors()
    n_hours = int(math.ceil(period / HOUR))
    ev = defaultdict(list)
    for e in K.events:
        ev[e['state']].append(e)

    def in_p(t):
        return t is not None and t < period

    def times(state, **match):
        return [e['demo_time_s'] for e in ev[state] if all(e.get(k) == v for k, v in match.items())]

    # Zone 05 / U2 per order
    unpack_start = {e['job']: e['demo_time_s'] for e in ev['Z05_PALLET_UNPACK_START']}
    unpack_cartons = {e['job']: e['cartons'] for e in ev['Z05_PALLET_UNPACK_START']}
    # a returned pallet keeps its job id and can be unpacked again later: pair the latest start with the next end
    picked = {}
    for st in ('Z05_PALLET_EMPTY', 'Z05_PALLET_PARTIAL_RETURN'):
        for e in ev[st]:
            s = unpack_start.get(e['job'])
            if s is not None and e['demo_time_s'] >= s and e['job'] not in picked:
                picked[e['job']] = e['demo_time_s']
    complete = {e['job']: e['demo_time_s'] for e in ev['COMPLETE']}
    u2_done = defaultdict(list)
    for e in ev['U2_CARTON_PLACED_ON_RACK']:
        u2_done[e['job']].append(e['demo_time_s'])
    for r, x in m.requests.items():
        x['unpack_s'] = unpack_start.get(r)
        x['picked_s'] = picked.get(r)
        x['cartons'] = unpack_cartons.get(r)
        x['u2_done_s'] = complete.get(r) if not x['partial'] else (max(u2_done[r]) if len(u2_done[r]) >= (x['cartons'] or 1) else None)
    reqs = list(m.requests.values())
    rets = list(m.returns.values())

    # workers and AGVs (factory tracker, three-state after finalize)
    tr = K.tracker

    def worker(key):
        w = tr.workers.get(key, {})
        return {'lam_viec': w.get('active_pct', 0.0), 'cho': w.get('cmd_wait_pct', 0.0), 'ranh': w.get('pure_idle_pct', w.get('idle_pct', 0.0)),
                'thung': w.get('cartons', 0), 'hop': w.get('med_boxes', 0)}
    groups = {
        'U1': [(f'U1-T{f}-N{b + 1}', worker(f'u1_{f}_{b}'), f) for f in floors for b in range(len(LG.BRANCHES))],
        'Z05': [(f'Z05-T{f}-CN{z + 1}', worker(f'z05_{f}_{z}'), f) for f in floors for z in range(len(LG.Z05_WORKERS))],
        'U2': [(f'U2-T{f}-S{u + 1}', worker(f'u2_{f}_{u}'), f) for f in floors for u in range(len(LG.U2_WORKERS))],
        'P1': [(f'P1-T{f}-S{s + 1:02d}', worker(f'p1_{f}_{s}'), f) for f in floors for s in range(len(LG.P1_STATIONS))],
    }
    agvs = []
    fleet = {aid for pools in (K.U1_AGV_POOLS, K.U2_AGV_POOLS, K.P1_AGV_POOLS) for pool in pools.values() for aid, _ in pool.entries}
    for aid in sorted(fleet | {a for a in tr.agvs if a.startswith(('u1_agv_', 'u2_agv_', 'p1_agv_'))}):
        a = tr.agvs.get(aid) or {'pure_idle_pct': 100.0}      # never given a mission: idle the whole period
        agvs.append({'id': aid, 'nhom': aid.split('_')[0].upper(), 'tang': int(aid.split('_')[2]),
                     'chuyen': a.get('missions_completed', a.get('missions_started', 0)), 'quang_duong_m': a.get('total_distance_m', 0.0),
                     'lam_viec': a.get('active_pct', 0.0), 'cho': a.get('wait_pct', 0.0), 'ranh': a.get('pure_idle_pct', 0.0),
                     # Hiệu suất = chạy + chờ (traffic / trong nhiệm vụ) + chờ pick tại trạm; rảnh = không nhiệm vụ, không sạc
                     'cho_pick': a.get('hold_pct', 0.0), 'sac': a.get('charge_pct', 0.0),
                     'hieu_suat': a.get('util_pct', a.get('active_pct', 0.0) + a.get('wait_pct', 0.0)),
                     # breakdown of 'cho': path traffic / next rack waiting for a free desk / other waits inside a mission
                     'giao_thong': a.get('traffic_pct', 0.0), 'cho_ban_trong': a.get('queue_pct', 0.0),
                     'cho_khac': max(0.0, a.get('wait_pct', 0.0) - a.get('traffic_pct', 0.0) - a.get('queue_pct', 0.0)),
                     'sac_gio': a.get('charge_s', 0.0) / HOUR, 'pin_cuoi': a.get('battery_remaining_pct')})
    routes = []
    for prefix, (code, area, desc) in ROUTES.items():
        tasks = [t for t in tr.agv_tasks if str(t['task_code']).startswith(prefix + '-')]
        done = [t for t in tasks if t.get('end_s') is not None and in_p(t['end_s'])]
        routes.append({'ma': prefix, 'lo_tuyen': code, 'khu': area, 'mo_ta': desc, 'chuyen': len(done), 'dang_chay': len(tasks) - len(done),
                       'chu_ky_s': stats([t['end_s'] - t['start_s'] for t in done]),
                       'theo_tang': {f: sum(1 for t in done if t.get('floor') == f) for f in floors}})

    def mean(rows, key):
        return sum(r[key] for r in rows) / len(rows) if rows else 0.0

    # picking desks, goods-to-person visits: wait for the rack, time the rack stands at the desk, whole AGV mission
    visits = {}
    for floor in floors:
        rec = [x for x in getattr(K, 'P1_VISIT_RECORDS', []) if x['floor'] == floor and in_p(x['end_s'])]
        if not rec:
            continue
        cyc = [t['end_s'] - t['start_s'] for t in tr.agv_tasks if str(t['task_code']).startswith('PK-P1V-')
               and t.get('floor') == floor and t.get('end_s') is not None and in_p(t['end_s'])]
        visits[str(floor)] = {'luot': len(rec), 'doi_rack_s': mean(rec, 'wait_s'), 'pick_s': mean(rec, 'pick_s'),
                              'nhiem_vu_s': sum(cyc) / len(cyc) if cyc else None,
                              'doi_rack_pct': 100 * sum(x['wait_s'] for x in rec) / (len(LG.P1_STATIONS) * m.period),
                              'so_tram': len(LG.P1_STATIONS), 'luot_yeu_cau_tram': float(p.get('p1_rack_visits_per_floor_per_shift') or 0) / len(LG.P1_STATIONS) * m.days,
                              'ky_s': m.period,
                              **{k: mean(rec, k) for k in ('wait_not_left_s', 'cho_xe_s', 'di_lay_s', 'cho_tram_s', 'cho_ra_s', 'cho_ra_traffic_s', 'doi_vao_s')},
                              'goi_truoc': int(p.get('p1_racks_called_ahead') or 0)}

    p1_demand = int(p.get('p1_cartons_per_station_per_shift') or 0) * len(floors) * len(LG.P1_STATIONS)
    p1_times = sorted(e['demo_time_s'] for e in ev['P1_PACKED_CARTON_COMPLETED'])

    def day_rows():
        rows = []
        for d in range(m.days):
            t0, t1 = d * S, (d + 1) * S
            w = lambda t: t is not None and t0 <= t < t1  # noqa: E731
            u1_arr = [x for x in m.u1 if w(x['t'])]
            p1_backlog = (p1_demand * (d + 1) - sum(1 for t in p1_times if t < t1)) if p1_demand else None
            rows.append({
                'ngay': d + 1,
                'u1_den': len(u1_arr),
                'u1_boc': sum(1 for x in m.u1 if w(x.get('done_s'))),
                'u1_ton_cuoi_ca': sum(1 for x in m.u1 if x['t'] < t1 and not (x.get('done_s') is not None and x['done_s'] < t1)),
                'z05_lenh': sum(1 for x in reqs if w(x['t'])),
                'z05_keo': sum(1 for x in reqs if w(x.get('cleared_s'))),
                'z05_ton_cuoi_ca': sum(1 for x in reqs if x['t'] < t1 and not (x.get('cleared_s') is not None and x['cleared_s'] < t1)),
                'u2_boc': sum(1 for e in ev['U2_CARTON_PLACED_ON_RACK'] if w(e['demo_time_s'])),
                'hoan_tam': sum(1 for x in rets if w(x.get('handed_s'))),
                'p1_dong_goi': sum(1 for e in ev['P1_PACKED_CARTON_COMPLETED'] if w(e['demo_time_s'])),
                'p1_ton_cuoi_ca': p1_backlog,
                'agv_chuyen': sum(1 for t in tr.agv_tasks if w(t.get('end_s'))),
                'cong_cho_keo_phut': stats([(x['cleared_s'] - x['gate_s']) / 60 for x in reqs if w(x.get('cleared_s')) and x.get('gate_s') is not None]),
            })
        return rows

    def hour_rows():
        rows = []
        by_h = defaultdict(list)
        for s in m.samples:
            by_h[int(s[0] // HOUR)].append(s)
        for h in range(n_hours):
            t0, t1 = h * HOUR, (h + 1) * HOUR
            w = lambda t: t is not None and t0 <= t < t1  # noqa: E731
            sm = by_h.get(h, [])
            avg = lambda i: (sum(s[i] for s in sm) / len(sm)) if sm else 0.0  # noqa: E731
            rows.append({'gio': h + 1, 'ngay': int(t0 // S) + 1, 'gio_trong_ca': int((t0 % S) // HOUR) + 1,
                         'u1_den': sum(1 for x in m.u1 if w(x['t'])), 'u1_boc': sum(1 for x in m.u1 if w(x.get('done_s'))),
                         'z05_keo': sum(1 for x in reqs if w(x.get('cleared_s'))),
                         'u2_boc': sum(1 for e in ev['U2_CARTON_PLACED_ON_RACK'] if w(e['demo_time_s'])),
                         'p1_dong_goi': sum(1 for e in ev['P1_PACKED_CARTON_COMPLETED'] if w(e['demo_time_s'])),
                         'agv_chuyen': sum(1 for t in tr.agv_tasks if w(t.get('end_s'))),
                         'u1_cho_tb': avg(1), 'z05_cho_tb': avg(2), 'vi_tri_z05_tb': avg(3), 'u2_hang_cho_tb': avg(4)})
        return rows

    per_floor = []
    for f in floors:
        per_floor.append({
            'tang': f,
            'u1_den': sum(1 for x in m.u1 if x['floor'] == f and in_p(x['t'])),
            'u1_boc': sum(1 for x in m.u1 if x['floor'] == f and in_p(x.get('done_s'))),
            'z05_keo': sum(1 for x in reqs if x.get('floor') == f and in_p(x.get('cleared_s'))),
            'u2_boc': sum(1 for e in ev['U2_CARTON_PLACED_ON_RACK'] if e['floor'] == f and in_p(e['demo_time_s'])),
            'hoan_tam': sum(1 for x in rets if x['floor'] == f and in_p(x.get('handed_s'))),
            'p1_dong_goi': sum(1 for e in ev['P1_PACKED_CARTON_COMPLETED'] if e['floor'] == f and in_p(e['demo_time_s'])),
            'agv_chuyen': sum(1 for t in tr.agv_tasks if t.get('floor') == f and in_p(t.get('end_s'))),
        })

    u1 = m.u1
    out = {
        'thoi_diem_xuat': datetime.now().strftime('%Y-%m-%d %H:%M:%S'), 'wall_s': wall_s,
        'thong_so': p, 'ky_danh_gia_s': period, 'so_ngay': m.days,
        'ke_hoach_ca': {'thung_le': int(p['loose_cartons_per_shift']), 'lenh_kho': requests_per_shift(p),
                        'xuat_het': int(p['outbound_full_per_shift'])},
        'thiet_bi': {
            'tang': len(floors), 'nhanh_u1': len(LG.BRANCHES), 'cn_z05': len(LG.Z05_WORKERS), 'tram_u2': len(LG.U2_WORKERS),
            'tram_p1': len(LG.P1_STATIONS), 'agv_u1': len(LG.U1_AGV_HOME_BRANCHES), 'agv_u2': len(LG.U2_AGV_HOME_STATIONS),
            'agv_p1': len(LG.P1_AGV_HOME_STATIONS), 'vi_tri_z05': sum(len(s) for s in K.UNPACK_SPOTS), 'o_k06': len(LG.K06_SLOTS_XY),
            'thung_moi_rack_u1': K.U1_PER_RACK, 'thung_moi_rack_u2': K.U2_PER_RACK, 'thung_moi_rack_p1': K.P1_PER_RACK,
            'suc_chua_trolley': K.TROLLEY_CAP, 'hop_moi_thung': int(K.C.get('u1_med_boxes_per_carton', 1)), 'cho_u2': K.U2_STAGING_CAP,
        },
        'tong': {
            'u1_den': sum(1 for x in u1 if in_p(x['t'])),
            'u1_boc': sum(1 for x in u1 if in_p(x.get('done_s'))),
            'z05_lenh': sum(1 for x in reqs if in_p(x['t'])),
            'z05_len_cong': sum(1 for x in reqs if in_p(x.get('gate_s'))),
            'z05_keo': sum(1 for x in reqs if in_p(x.get('cleared_s'))),
            'z05_boc_xong': sum(1 for x in reqs if in_p(x.get('picked_s'))),
            'z05_thung_lay': sum(e['cartons'] for e in ev['Z05_PALLET_UNPACK_START'] if in_p(e['demo_time_s'])),
            'z05_thung_giao_u2': sum(1 for e in ev['Z05_CARTON_DELIVERED_TO_U2'] if in_p(e['demo_time_s'])),
            'u2_boc': sum(1 for e in ev['U2_CARTON_PLACED_ON_RACK'] if in_p(e['demo_time_s'])),
            'hoan_tam_bat_dau': sum(1 for x in rets if in_p(x.get('start_s'))),
            'hoan_tam_giao': sum(1 for x in rets if in_p(x.get('handed_s'))),
            'p1_dong_goi': sum(1 for e in ev['P1_PACKED_CARTON_COMPLETED'] if in_p(e['demo_time_s'])),
            'agv_chuyen': sum(1 for t in tr.agv_tasks if in_p(t.get('end_s'))),
        },
        'chu_ky_phut': {
            'u1_cho_mo': stats([(x['open_s'] - x['t']) / 60 for x in u1 if x.get('open_s') is not None]),
            'u1_den_xong': stats([(x['done_s'] - x['t']) / 60 for x in u1 if x.get('done_s') is not None]),
            'z05_cho_vi_tri': stats([(x['spot_s'] - x['t']) / 60 for x in reqs if x.get('spot_s') is not None]),
            'z05_lenh_len_cong': stats([(x['gate_s'] - x['t']) / 60 for x in reqs if x.get('gate_s') is not None]),
            'cong_cho_keo': stats([(x['cleared_s'] - x['gate_s']) / 60 for x in reqs if x.get('cleared_s') is not None and x.get('gate_s') is not None]),
            'z05_boc_pallet': stats([(x['picked_s'] - x['unpack_s']) / 60 for x in reqs if x.get('picked_s') and x.get('unpack_s')]),
            'z05_cong_den_u2_xong': stats([(x['u2_done_s'] - x['gate_s']) / 60 for x in reqs if x.get('u2_done_s') and x.get('gate_s')]),
            'hoan_vi_tri_den_giao': stats([(x['handed_s'] - x['start_s']) / 60 for x in rets if x.get('handed_s') is not None]),
            'hoan_cho_cong': stats([(x['gate_free_s'] - x['staged_s']) / 60 for x in rets if x.get('gate_free_s') is not None and x.get('staged_s') is not None]),
        },
        'cong_nhan': {g: [{'id': i, 'tang': f, **v} for i, v, f in rows] for g, rows in groups.items()},
        'tb_cong_nhan': {g: {k: mean([v for _, v, _ in rows], k) for k in ('lam_viec', 'cho', 'ranh')} for g, rows in groups.items()},
        'agv': agvs,
        'p1_luot_rack': visits,
        'tb_agv': {g: {k: mean([a for a in agvs if a['nhom'] == g], k) for k in ('lam_viec', 'cho', 'ranh', 'cho_pick', 'sac', 'hieu_suat', 'giao_thong', 'cho_ban_trong', 'cho_khac')}
                   for g in ('U1', 'U2', 'P1')},
        'lo_tuyen': routes,
        'giao_thong_agv': dict(K.agv_traffic_stats),
        'p1_theo_tram': [{'tang': f, 'tram': s + 1, 'thung': m.p1_done[(f, s)]} for f in floors for s in range(len(LG.P1_STATIONS))],
        'max': {'u1_cho': max((s[1] for s in m.samples), default=0), 'z05_cho': max((s[2] for s in m.samples), default=0),
                'vi_tri_z05': max((s[3] for s in m.samples), default=0), 'u2_hang_cho': max((s[4] for s in m.samples), default=0)},
        'theo_tang': per_floor, 'ngay': day_rows(), 'gio': hour_rows(),
        'lenh': reqs, 'hoan': [{'job': j, **v} for j, v in m.returns.items()],
    }
    out['kho_luu_tru'] = storage_flow(p, K, m.days, S)
    for d, row in enumerate(out['ngay']):
        row['kho_vao_lo'] = out['kho_luu_tru']['vao']['lo'][d]
        row['kho_ra_lo'] = out['kho_luu_tru']['ra']['lo'][d]
        row['p1_lo'] = row['p1_dong_goi'] * units_per_pack_carton(p)
    out['thiet_bi']['lo_moi_thung_dong_goi'] = units_per_pack_carton(p)
    out['thiet_bi']['lo_moi_thung'] = units_per_carton(p)
    return out


def run_module(m):
    loop = asyncio.new_event_loop()
    loop.set_exception_handler(lambda _loop, _ctx: None)
    try:
        loop.run_until_complete(m.run())
    finally:
        asyncio.set_event_loop(None)


def main():
    ap = argparse.ArgumentParser(description='Module 4 - Vận chuyển')
    ap.add_argument('--config', default=str(DEFAULT_CONFIG))
    ap.add_argument('--days', type=int)
    ap.add_argument('--view', action='store_true', help='điều khiển cảnh 3D van_chuyen.sdf đang mở trong Gazebo')
    ap.add_argument('--out', default=None)
    ap.add_argument('--no-report', action='store_true')
    ap.add_argument('--set', action='append', default=[], metavar='KHOA=GIA_TRI')
    ap.add_argument('--report-only', action='store_true', help='dựng lại báo cáo từ ket_qua_van_chuyen_day_du.json')
    args = ap.parse_args()
    out_dir = Path(args.out) if args.out else ROOT / 'reports' / 'van_chuyen' / ('xem-3d' if args.view else '')
    if args.report_only:
        from report_van_chuyen import export
        r = json.loads((out_dir / 'ket_qua_van_chuyen_day_du.json').read_text(encoding='utf-8'))
        print(f'Báo cáo Excel: {export(r, out_dir)}', flush=True)
        return
    overrides = {}
    for item in args.set:
        key, _, raw = item.partition('=')
        try:
            overrides[key.strip()] = json.loads(raw)
        except json.JSONDecodeError:
            overrides[key.strip()] = raw
    p = load_config(args.config, overrides)
    if args.days:
        p['days'] = args.days
    elif args.view:
        p['days'] = int(p['view_days'])
    m = TransportModule(p, view=args.view)
    print(f"Module Vận chuyển: {p['days']} ngày x {p['cycle_duration_s'] / 3600:g} giờ{' (xem 3D, tua x' + str(p['view_speed_multiplier']) + ')' if args.view else ''}. "
          f"{p['loose_cartons_per_shift']} thùng lẻ/ca đến U1, {requests_per_shift(p)} pallet kho/ca đến Zone 05, "
          f"P1 {'liên tục' if not p.get('p1_cartons_per_station_per_shift') else str(p['p1_cartons_per_station_per_shift']) + ' thùng/trạm/ca'}.", flush=True)
    import signal

    def stop_signal(*_):
        raise KeyboardInterrupt()
    # run-van_chuyen.sh stops a view run with SIGTERM when the Gazebo window is closed (a background job ignores SIGINT).
    signal.signal(signal.SIGTERM, stop_signal)
    signal.signal(signal.SIGINT, stop_signal)
    t0 = time.perf_counter()
    try:
        run_module(m)
    except (KeyboardInterrupt, RuntimeError) as exc:
        if isinstance(exc, RuntimeError) and not (m.view and 'Gazebo' in str(exc)):
            raise
        print('Dừng giữa chừng: báo cáo phần đã chạy.', flush=True)
        m.K.STOP_REQUESTED = True
        m.period = min(m.period, m.now())   # stopped early (e.g. Gazebo window closed): report the simulated part only
        m.K.tracker.finalize(m.period, 'Dừng giữa chừng')
    wall = time.perf_counter() - t0
    r = summarize(m, wall)
    tg = r['tong']
    print(f"Xong sau {wall:.0f} giây máy. U1 bóc {tg['u1_boc']}/{tg['u1_den']} thùng; Zone 05 kéo {tg['z05_keo']}/{tg['z05_lenh']} pallet, "
          f"U2 bóc {tg['u2_boc']} thùng; hoàn kho {tg['hoan_tam_giao']} pallet; P1 đóng gói {tg['p1_dong_goi']} thùng; "
          f"AGV {tg['agv_chuyen']} chuyến.", flush=True)
    kho = r['kho_luu_tru']
    print(f"Kho 04 vào: {sum(kho['vao']['lo']) / m.days:,.0f} lọ/ngày. Kho 04 ra bàn picking: {sum(kho['ra']['lo']) / m.days:,.0f} lọ/ngày"
          f"{' / yêu cầu ' + format(kho['muc_tieu_ra_ngay'], ',') if kho['muc_tieu_ra_ngay'] else ''} ({kho['lo_moi_thung']} lọ/thùng).", flush=True)
    pack = units_per_pack_carton(p)
    print(f"P1 đóng gói: {tg['p1_dong_goi'] * pack / m.days:,.0f} lọ/ngày ({pack} lọ/thùng đóng gói).", flush=True)
    out_dir.mkdir(parents=True, exist_ok=True)
    summary = {k: v for k, v in r.items() if k not in ('lenh', 'hoan', 'gio')}
    (out_dir / 'ket_qua_van_chuyen.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2, default=str), encoding='utf-8')
    (out_dir / 'ket_qua_van_chuyen_day_du.json').write_text(json.dumps(r, ensure_ascii=False, default=str), encoding='utf-8')
    if not args.no_report:
        from report_van_chuyen import export
        print(f'Báo cáo Excel: {export(r, out_dir)}', flush=True)


if __name__ == '__main__':
    main()
    sys.stdout.flush()
    sys.stderr.flush()
    import os
    os._exit(0)
