"""Mô phỏng tổng: the 4 modules run together in the full factory model (controller.py main), hand-overs included.

Nothing of the process is re-implemented here and there are no stubs: controller.main runs Docking -> automated
warehouse -> sorting -> 4-floor building as one system. This runner only
  1. takes every business parameter from the 4 module configs (single source of truth),
  2. switches on the decisions taken while building the modules (they live in the shared code):
       odd_gt10_destination = "kho"        odd > 10 cartons/SKU pallets go to the warehouse buffer (Module 1)
       outbound_schedule = "even"          outbound orders spread evenly over the shift (Module 2)
       p1_cartons_per_station_per_shift    P1 order demand (Module 4)
       FIFO dock crew, 30 % odd returns per floor, shift-end AGV wake-up   (already in controller.py / dock_flow.py)
  3. measures every module and every hand-over from the events of the one run (report_tong_hop.py).
See QUY_TAC_TONG_HOP.md.

  python3 run_tong_hop.py [--days N] [--set module.key=value ...]
"""
import argparse
import asyncio
import builtins
import io
import json
import os
import re
import sys
import time
from collections import defaultdict
from contextlib import redirect_stdout
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
MODULES = HERE.parent
ROOT = HERE.parents[1]
for p in (ROOT, MODULES, MODULES / 'docking'):
    sys.path.insert(0, str(p))
from report_common import HOUR, stats  # noqa: E402

OUT = ROOT / 'reports' / 'tong_hop'
CONFIGS = {'docking': MODULES / 'docking' / 'docking_config.json', 'kho': MODULES / 'kho_tu_dong' / 'kho_config.json',
           'sorting': MODULES / 'sorting' / 'sorting_config.json', 'van_chuyen': MODULES / 'van_chuyen' / 'van_chuyen_config.json'}


def read_json(path):
    return {k: v for k, v in json.loads(Path(path).read_text(encoding='utf-8')).items() if not k.startswith('_')}


def load_inputs(overrides=None):
    """Module parameters (overrides: {'module.key': value}) -> (module configs, controller config keys)."""
    import docking_common
    mods = {name: read_json(path) for name, path in CONFIGS.items()}
    for key, val in (overrides or {}).items():
        mod, _, k = key.partition('.')
        if mod not in mods or not k:
            raise ValueError(f'--set phải có dạng module.khoa=gia_tri, module thuộc {list(mods)}: {key}')
        mods[mod][k] = val
    dk, _ = docking_common.load_config(CONFIGS['docking'], mods['docking'])
    kh, so, vc = mods['kho'], mods['sorting'], mods['van_chuyen']
    shift = float(dk['cycle_duration_s'])
    for name, m in (('kho', kh), ('sorting', so), ('van_chuyen', vc)):
        if float(m['cycle_duration_s']) != shift:
            raise ValueError(f'cycle_duration_s của {name} ({m["cycle_duration_s"]}) khác Docking ({shift})')
    c = {k: dk[k] for k in (
        'cycle_duration_s', 'inbound_trucks_per_day', 'inbound_cartons_per_truck', 'inbound_truck_interval_s',
        'warehouse_inbound_target', 'warehouse_inbound_odd_gt10_target', 'warehouse_inbound_odd_lt10_target', 'odd_gt10_destination',
        'dock_active_count', 'dock_active_ids', 'dock_worker_pool', 'dock_workers_per_truck', 'dock_carton_s_range',
        'dock_stage_pallet_s', 'dock_pallet_scan_s', 'dock_sku_entry_s', 'dock_wrap_s', 'worker_walk_speed_range_mps',
        'dock_pallet_speed', 'dock_max_cartons_per_pallet', 'truck_mode', 'truck_count_visible')}
    c['warehouse_inbound_odd_target'] = int(dk['warehouse_inbound_odd_gt10_target']) + int(dk['warehouse_inbound_odd_lt10_target'])
    c['fixed_cartons_per_pallet'] = 30
    c.update({'warehouse_outbound_target': int(kh['outbound_full_per_shift']), 'z05_partial_return_every': int(kh['partial_every']),
              'z05_partial_unpack_cartons': int(kh['z05_partial_unpack_cartons']), 'z05_cartons_per_pallet': int(kh['z05_cartons_per_pallet']),
              'initial_outbound_pallets': int(kh['initial_stock_pallets']), 'outbound_schedule': 'even',
              'last_order_before_end_s': float(kh.get('last_order_before_end_s') or 0)})
    c.update({k: kh[k] for k in ('agv_speed', 'shuttle_speed', 'lift_speed', 'shuttle_positioning_s', 'shuttle_turn_s', 'shuttle_lift_s',
                                 'lift_settle_s', 'conveyor_speed') if k in kh})
    c.update({k: so[k] for k in ('loose_unpack_s_range', 'carton_conveyor_speed', 'carton_belt_pitch_m')})
    c.update({k: so[k] for k in ('diverter_speed_mps', 'diverter_raise_s', 'diverter_lower_s')})
    c.update({k: vc[k] for k in ('u1_open_carton_s', 'u1_pick_box_s', 'u2_open_carton_s', 'u2_pick_box_s', 'p1_pick_box_s',
                                 'p1_cartons_per_station_per_shift', 'u1_agv_speed', 'u2_agv_speed', 'p1_agv_speed', 'z05_walk_speed')})
    for key in ('u1_workers_per_station', 'u2_workers_per_station', 'p1_workers_per_station'):
        c[key] = int(vc.get(key) or 1)
    c['z05_waiting_per_spot'] = int(vc.get('z05_waiting_per_spot') or 0)
    c['u2_spare_rack_trolley'] = bool(vc.get('u2_spare_rack_trolley'))
    return mods, dk, c


def load_controller(c, mods, days, step_dt, seed, out=OUT, view_speed=None):
    """view_speed: drive the 3D scene tong_hop.sdf open in Gazebo in real time x view_speed (run-tong_hop.sh view)."""
    dur = str(float(days) * float(c['cycle_duration_s']))
    if view_speed:
        sys.argv = ['controller.py', '--continuous', '--duration', dur]
    else:
        sys.argv = ['controller.py', '--fast', '--no-gz', '--continuous', '--step-dt', str(float(step_dt)), '--duration', dur]
    import bo_tri
    os.environ['MO_PHONG_CAD52_WAREHOUSE'] = '1'
    bo_tri.apply(mods['van_chuyen'], mods['sorting'])   # AGVs, Zone 05 workers / spots, sorting spots / operators
    with redirect_stdout(io.StringIO()):
        import controller as K
    # AGV routes of the (unchanged) CAD path network are kept on disk between runs: the route search was about half
    # of the run time. The file name carries a signature of the network, so a new layout starts a new file.
    K.AN.enable_route_cache(Path(K.__file__).resolve().parent / '.cache')
    K.C.update(c)
    if view_speed:
        import view_common
        K.C['speed_multiplier'] = float(view_speed)
        # The scene shows one floor of the 4-floor building in full: send only the poses of models that exist in it.
        cfg = json.loads((Path(__file__).resolve().parent / 'tong_hop_config.json').read_text(encoding='utf-8'))
        if cfg.get('view_gop_cong_nhan'):
            # Light scene: a worker is one model (limbs merged into the torso, build_tong_hop_world.merge_workers).
            # Keep it upright: the torso lean of picking would tip the merged legs too.
            torso = re.compile(r'op\d+_torso$')
            def adjust(n, v):
                if len(v) >= 6 and torso.match(n):
                    return (*v[:4], 0., *v[5:])
                return v
            view_common.install_flush_filter(K, adjust)
        else:
            view_common.install_flush_filter(K)
        K.EXTEND_PALLET_POOL = True   # extra pallet models are unseen names: the filter drops their poses
        import view_pallet           # ...unless view_pallet lends them a display model while out of the rack
        view_pallet.install(K)
    # Constants controller.py derives from config.json at import time.
    K.apply_gt10_destination()
    K.OUTBOUND_TARGET = int(c['warehouse_outbound_target'])
    K.TRUCK_MODE = True
    K.Z05_PARTIAL_EVERY = int(c['z05_partial_return_every'])
    K.Z05_PARTIAL_CARTONS = int(c['z05_partial_unpack_cartons'])
    K.Z05_WAITING_PER_SPOT = max(0, min(K.LG.FF.UNPACK_POSITIONS, int(c.get('z05_waiting_per_spot') or 0)))
    K.Z05_SPOT_CAP = K.z05_spot_cap(K.Z05_WAITING_PER_SPOT)   # buffer places per unpack station (pallet unpacked in place)
    kh, vc = mods['kho'], mods['van_chuyen']
    K.SHUTTLE_CONT_S = float(kh['shuttle_continuous_hours']) * HOUR
    K.SHUTTLE_CHARGE_S = float(kh['shuttle_charge_hours']) * HOUR
    for key, attr in (('u1_cartons_per_rack', 'U1_PER_RACK'), ('u2_cartons_per_rack', 'U2_PER_RACK')):
        if vc.get(key):
            setattr(K, attr, max(1, int(vc[key])))
    # Unit-level keys of Module 4, applied exactly as run_van_chuyen.load_controller does: units handled one by one per
    # carton at U1 / U2, P1 packing per unit, and the P1 demand derived from the daily output of the storage area.
    for key in ('units_per_carton', 'units_per_pack_carton', 'p1_pack_unit_s', 'p1_carton_handle_s',
                'storage_out_units_per_day', 'p1_rack_visits_per_floor_per_shift',   # P1 goods-to-person visits
                'p1_racks_called_ahead', 'p1_rack_swap_in_s', 'p1_trolley_never_blocks'):
        K.C[key] = vc.get(key)
    target = vc.get('storage_out_units_per_day')
    if target:
        import math
        stations = len(K.LG.floors()) * len(K.LG.P1_STATIONS)
        per_carton = int(vc.get('units_per_pack_carton') or vc.get('units_per_carton') or 1)
        vc['p1_cartons_per_station_per_shift'] = math.ceil(float(target) / per_carton / stations)
    c['p1_cartons_per_station_per_shift'] = K.C['p1_cartons_per_station_per_shift'] = vc.get('p1_cartons_per_station_per_shift')
    K._WORKER_RNG.seed(int(seed))
    # The dock crew / doors are built from the configuration at import: rebuild them with the module values.
    K.dock_flow = K.DockFlow(K.C, K.engine, K.send, K.poses, K.args.fast, lambda state, **kw: K.loose_event(state, **kw))
    K.dock_flow.clock = lambda: K.scheduler.time
    if len(c.get('inbound_pickup_slots', K.INBOUND_PICKUP_SLOTS)) != len(K.INBOUND_PICKUP_SLOTS):
        print('Lưu ý: mô phỏng tổng dùng đủ ô buffer theo CAD (even/odd_buffer_count của Docking không áp dụng).', flush=True)
    # Outputs of this run go to reports/tong_hop (not over the files of a normal full-model run).
    files = Path(out) / 'chi_tiet_mo_hinh_tong'
    files.mkdir(parents=True, exist_ok=True)
    K.ROOT = files
    K._write_event = lambda record: None
    K.events = []
    keep = ('[TIẾN ĐỘ]', '[HOÀN THÀNH]', 'Excel report saved')
    K.print = lambda *a, **kw: builtins.print(*a, **kw) if a and str(a[0]).startswith(keep) else None
    return K


# ---------------------------------------------------------------- KPI summary (from the events of the one run)
def n_loose_ops(K):
    """Sorting operators that work in this run (operator_count of Module 3, at most the CAD positions)."""
    n = len(K.LG.OPERATORS)
    return max(1, min(n, int(K.C.get('loose_operator_count') or n)))


def summarize(K, mods, dk, c, days, wall_s, elapsed=None):
    """elapsed: simulated seconds actually run when the 3D view stopped before the end of the shift; the outputs are
    then compared with the plan of that part of the shift (plan x elapsed / shift), not with the plan of a full shift."""
    S = float(c['cycle_duration_s'])
    period = days * S if elapsed is None else min(days * S, float(elapsed))
    ev = defaultdict(list)
    for e in K.events:
        ev[e['state']].append(e)
    T = lambda st, cond=None: sorted(e['demo_time_s'] for e in ev[st] if cond is None or cond(e))  # noqa: E731
    tr = K.tracker
    trucks = list(tr.trucks.values())
    lt10_cartons = sum(p['cartons'] for d in range(1) for t in __import__('truck_plan').build_day_plan(K.C, d) for p in t['pallets']
                       if p.get('odd_type') == 'lt10')
    vc, kh = mods['van_chuyen'], mods['kho']
    stations = len(K.LG.P1_STATIONS) * len(K.LG.floors())
    p1_demand = int(vc.get('p1_cartons_per_station_per_shift') or 0) * stations
    every = int(kh['partial_every'])
    req_shift = int(round(int(kh['outbound_full_per_shift']) * every / (every - 1))) if every > 1 else int(kh['outbound_full_per_shift'])
    partial_shift = req_shift - int(kh['outbound_full_per_shift'])
    u2_cartons = int(kh['outbound_full_per_shift']) * int(kh['z05_cartons_per_pallet']) + partial_shift * int(kh['z05_partial_unpack_cartons'])
    gt10_kho = str(c['odd_gt10_destination']).lower() == 'kho'
    kho_pallets = int(c['warehouse_inbound_target']) + (int(c['warehouse_inbound_odd_gt10_target']) if gt10_kho else 0)
    sort_pallets = int(c['warehouse_inbound_odd_lt10_target']) + (0 if gt10_kho else int(c['warehouse_inbound_odd_gt10_target']))
    z05_cartons = []
    for e in ev['Z05_PALLET_UNPACK_START']:
        z05_cartons += [e['demo_time_s']] * int(e['cartons'])
    returns_in = T('Z05_PALLET_PARTIAL_RETURN')
    branch_in = T('CARTON_WAITING_UNPACK')
    truck_in = sorted(t['arrival_s'] for t in trucks)
    truck_out = sorted(t['released_s'] for t in trucks if t['released_s'] is not None)

    # stage: module, name, unit, plan per shift, input times, output times, standalone key
    stages = [
        ('Docking', 'Xe tải được giải phóng', 'xe', int(c['inbound_trucks_per_day']), truck_in, truck_out, ('docking', 'xe')),
        ('Docking', 'Pallet tới buffer nhập kho', 'pallet', kho_pallets, None, T('PICKUP_BAY_LOADED'), ('docking', 'pallet_kho')),
        ('Docking', 'Pallet lẻ tới vị trí cấp băng sorting', 'pallet', sort_pallets, None, T('LOOSE_PALLET_ON_SPOT'), ('docking', 'pallet_sorting')),
        ('Kho tự động', 'Nhập kho: pallet cất vào kệ', 'pallet', kho_pallets, T('PICKUP_BAY_LOADED'), T('PALLET_STORED'), ('kho_tu_dong', 'nhap_cat')),
        ('Kho tự động', 'Xuất kho: pallet ra cổng tầng', 'pallet', req_shift, T('OUTBOUND_REQUEST_QUEUED'), T('PALLET_EXIT_GATE'), ('kho_tu_dong', 'xuat_ra_cong')),
        ('Kho tự động', 'Hoàn kho: pallet cất lại kệ', 'pallet', partial_shift, returns_in,
         T('PALLET_RETURNED_TO_STORAGE'), ('kho_tu_dong', 'hoan_cat')),
        ('Sorting', 'Pallet lẻ bốc hết lên băng', 'pallet', sort_pallets, T('LOOSE_PALLET_ON_SPOT'), T('LOOSE_PALLET_EMPTY'), ('sorting', 'pallet_het')),
        ('Sorting', 'Thùng lẻ tới đầu nhánh 4 tầng', 'thùng', lt10_cartons, T('CARTON_ON_BELT'), branch_in, ('sorting', 'thung_den_tang')),
        ('Vận chuyển', 'U1: thùng bóc vào tote', 'thùng', lt10_cartons, T('CARTON_WAITING_UNPACK'), T('CARTON_PLACED_ON_RACK'),
         ('van_chuyen', 'u1_boc')),
        ('Vận chuyển', 'Zone 05: pallet kéo khỏi cổng', 'pallet', req_shift, T('PALLET_EXIT_GATE'), T('UNPACK_SPOT'), ('van_chuyen', 'z05_keo')),
        ('Vận chuyển', 'U2: thùng bóc vào tote', 'thùng', u2_cartons, sorted(z05_cartons), T('U2_CARTON_PLACED_ON_RACK'), ('van_chuyen', 'u2_boc')),
        ('Vận chuyển', 'P1: thùng đóng gói', 'thùng', p1_demand or None, None, T('P1_PACKED_CARTON_COMPLETED'), ('van_chuyen', 'p1_dong_goi')),
    ]
    def count_before(times, t):
        import bisect
        return bisect.bisect_left(times, t)
    rows = []
    for mod, name, unit, plan, tin, tout, sa in stages:
        plan_total = round(plan * period / S) if plan else None
        if tin is None and plan:       # planned input spread evenly over each shift
            tin_count = lambda t, plan=plan: plan * min(t, period) / S  # noqa: E731
        else:
            tin_count = (lambda t, tin=tin: count_before(tin, t)) if tin is not None else None
        backlog = [round(tin_count((d + 1) * S) - count_before(tout, (d + 1) * S)) if tin_count else None for d in range(days)]
        daily_out = [count_before(tout, (d + 1) * S) - count_before(tout, d * S) for d in range(days)]
        rows.append({'module': mod, 'chi_tieu': name, 'don_vi': unit, 'ke_hoach_ca': plan, 'ke_hoach': plan_total,
                     'dau_vao': count_before(tin, period) if tin is not None else None, 'dau_ra': count_before(tout, period),
                     'ton_cuoi_ca': backlog, 'ra_theo_ngay': daily_out, 'chay_rieng_khoa': list(sa)})

    def pair_cycle(start_state, end_state, key='job'):
        t0 = {}
        out = []
        for e in K.events:
            if e['state'] == start_state and e.get(key) is not None:
                # latest start: a returned pallet keeps its job id and can be dispatched / unpacked again days later
                t0[e[key]] = e['demo_time_s']
            elif e['state'] == end_state and e.get(key) in t0:
                out.append(e['demo_time_s'] - t0.pop(e[key]))
        return out

    def carton_cycle(start_state, end_states):
        t0, out = {}, []
        for e in K.events:
            if e['state'] == start_state:
                t0[e.get('carton')] = e['demo_time_s']
            elif e['state'] in end_states and e.get('carton') in t0:
                out.append(e['demo_time_s'] - t0.pop(e['carton']))
        return out
    slot_wait = defaultdict(list)
    for e in ev['DOCK_SLOT_WAIT']:
        slot_wait[e.get('classification')].append(float(e.get('wait_s', 0)))
    gate_wait = [float(e.get('wait_s', 0)) for e in ev['DOCK_GATE_WAIT']]
    rel = [(t['released_s'] - t['arrival_s']) / 60 for t in trucks if t['released_s'] is not None]
    handover = {
        'xe_giai_phong_phut': stats(rel),
        'dock_cho_o_buffer_s': {k: stats(v) for k, v in slot_wait.items()},
        'dock_cho_loi_di_s': stats(gate_wait),
        'buffer_cho_xe_nang_phut': stats([x / 60 for x in pair_cycle('PICKUP_BAY_LOADED', 'AGV_CARRY_TO_INBOUND')]),
        'nhap_buffer_den_cat_phut': stats([x / 60 for x in pair_cycle('PICKUP_BAY_LOADED', 'PALLET_STORED')]),
        'cong_cho_z05_keo_s': stats(pair_cycle('PALLET_EXIT_GATE', 'UNPACK_SPOT')),
        'xuat_tam_boc_den_hoan_s': stats(pair_cycle('Z05_PALLET_UNPACK_START', 'Z05_PALLET_PARTIAL_RETURN')),
        'hoan_bat_dau_den_cat_phut': stats([x / 60 for x in pair_cycle('Z05_PALLET_PARTIAL_RETURN', 'PALLET_RETURNED_TO_STORAGE')]),
        'thung_cho_u1_phut': stats([x / 60 for x in carton_cycle('CARTON_WAITING_UNPACK', ('WORKER_OPEN_CARTON',))]),
        'bang_tai_s': stats(carton_cycle('CARTON_ON_BELT', ('CARTON_WAITING_UNPACK',))),
        'lenh_den_cong_phut': stats([x / 60 for x in pair_cycle('OUTBOUND_REQUEST_QUEUED', 'OUTBOUND_DISPATCH', key='job')]),
    }
    # request -> gate cycle (requests and pallets are different ids: OUTBOUND_DISPATCH carries the request)
    req_t = {e['job']: e['demo_time_s'] for e in ev['OUTBOUND_REQUEST_QUEUED']}
    cur, gate_cycle = {}, []
    for e in K.events:
        if e['state'] == 'OUTBOUND_DISPATCH':
            cur[e['job']] = e.get('request')
        elif e['state'] == 'PALLET_EXIT_GATE' and e['job'] in cur:
            r = cur.pop(e['job'])
            if r in req_t:
                gate_cycle.append((e['demo_time_s'] - req_t[r]) / 60)
    handover['lenh_den_cong_phut'] = stats(gate_cycle)
    # cycle times of the module overview blocks (section E of each module report)
    handover.update({
        'xe_cho_cua_phut': stats([(t['docked_s'] - t['arrival_s']) / 60 for t in trucks if t.get('docked_s') is not None]),
        'xe_tai_cua_phut': stats([(t['released_s'] - t['docked_s']) / 60 for t in trucks
                                  if t.get('docked_s') is not None and t['released_s'] is not None]),
        'pallet_le_tren_vi_tri_phut': stats([x / 60 for x in pair_cycle('LOOSE_PALLET_ON_SPOT', 'LOOSE_PALLET_EMPTY', key='pallet')]),
        'u1_den_xong_phut': stats([x / 60 for x in carton_cycle('CARTON_WAITING_UNPACK', ('CARTON_PLACED_ON_RACK',))]),
    })

    def three(d, wait_key='cmd_wait_pct'):
        # AGV: chờ = traffic + chờ trong nhiệm vụ + chờ pick tại trạm; sạc tách khỏi rảnh (rảnh thực = không nhiệm vụ)
        return {'lam_viec': d.get('active_pct', 0.0), 'cho': d.get(wait_key, 0.0) + d.get('hold_pct', 0.0),
                'sac': d.get('charge_pct', 0.0), 'ranh': d.get('pure_idle_pct', d.get('idle_pct', 0.0))}

    def group(items, wait_key='cmd_wait_pct'):
        items = list(items)
        if not items:
            return None
        g = [three(x, wait_key) for x in items]
        return {'so_luong': len(g), **{k: sum(x[k] for x in g) / len(g) for k in ('lam_viec', 'cho', 'sac', 'ranh')}}
    W = tr.workers
    resources = [
        ('Docking', 'Cửa dock (có xe đang xử lý)', group([w for k, w in W.items() if k.startswith('dock_')])),
        ('Kho tự động', 'Xe nâng người lái', group([a for k, a in tr.agvs.items() if k.startswith('agv_')], 'wait_pct')),
        ('Kho tự động', 'Shuttle chính', group([s for k, s in tr.shuttles.items() if s.get('index', 0) <= 9 and str(k) != 'shuttle_9'])),
        ('Kho tự động', 'Thang nhập', group([l for k, l in tr.lifts.items() if str(k).startswith('in_')])),
        ('Kho tự động', 'Thang xuất', group([l for k, l in tr.lifts.items() if str(k).startswith('out_')])),
        # operator_count of Module 3: the tracker registers every CAD operator, only the first n work.
        ('Sorting', 'Công nhân bốc hàng lẻ', group([w for k, w in W.items() if k.startswith('op_') and k[3:].isdigit()
                                                     and int(k[3:]) < n_loose_ops(K)])),
        ('Vận chuyển', 'Công nhân U1', group([w for k, w in W.items() if k.startswith('u1_')])),
        ('Vận chuyển', 'Công nhân Zone 05', group([w for k, w in W.items() if k.startswith('z05_')])),
        ('Vận chuyển', 'Công nhân U2', group([w for k, w in W.items() if k.startswith('u2_')])),
        ('Vận chuyển', 'Công nhân P1', group([w for k, w in W.items() if k.startswith('p1_')])),
        ('Vận chuyển', 'AGV U1', group([a for k, a in tr.agvs.items() if k.startswith('u1_agv_')], 'wait_pct')),
        ('Vận chuyển', 'AGV U2', group([a for k, a in tr.agvs.items() if k.startswith('u2_agv_')], 'wait_pct')),
        ('Vận chuyển', 'AGV P1', group([a for k, a in tr.agvs.items() if k.startswith('p1_agv_')], 'wait_pct')),
    ]
    stock_end = int(c['initial_outbound_pallets']) + len(T('PALLET_STORED')) + len(T('PALLET_RETURNED_TO_STORAGE')) - len(T('OUTBOUND_DISPATCH'))
    return {
        'thoi_diem_xuat': datetime.now().strftime('%Y-%m-%d %H:%M:%S'), 'wall_s': wall_s, 'so_ngay': days, 'ca_s': S,
        'ky_danh_gia_s': period, 'tham_so': {'module': mods, 'controller': {k: v for k, v in c.items() if k not in ('inbound_pickup_slots', 'loose_pallet_spots')}},
        'ke_hoach': {'xe': int(c['inbound_trucks_per_day']), 'pallet_kho': kho_pallets, 'pallet_sorting': sort_pallets, 'lenh_xuat': req_shift,
                     'thung_le': lt10_cartons, 'thung_u2': u2_cartons, 'p1': p1_demand, 'gt10_di_kho': gt10_kho},
        'cong_doan': rows, 'ban_giao': handover,
        'nguon_luc': [{'module': m, 'ten': n, **g} for m, n, g in resources if g],
        'ton_kho': {'dau': int(c['initial_outbound_pallets']), 'cuoi': stock_end},
        'lo_tuyen_agv': {p: sum(1 for t in tr.agv_tasks if str(t['task_code']).startswith(p + '-') and t.get('end_s') is not None and t['end_s'] < period)
                         for p in ('UNP-U1T', 'UNP-U2T', 'UNP-U1R', 'UNP-U2R', 'PK-P1R', 'PK-P1V', 'PK-P1T')},
        'giao_thong_agv': dict(K.agv_traffic_stats),
    }


def main():
    ap = argparse.ArgumentParser(description='Mô phỏng tổng: 4 module chạy cùng nhau')
    ap.add_argument('--days', type=int)
    ap.add_argument('--set', action='append', default=[], metavar='MODULE.KHOA=GIA_TRI',
                    help='ghi đè thông số module, ví dụ --set van_chuyen.u2_cartons_per_rack=16')
    ap.add_argument('--out', default=None)
    ap.add_argument('--report-only', action='store_true', help='dựng lại báo cáo từ ket_qua_tong_hop.json')
    ap.add_argument('--view', action='store_true', help='điều khiển cảnh 3D tong_hop.sdf đang mở trong Gazebo (run-tong_hop.sh view)')
    args = ap.parse_args()
    out = Path(args.out) if args.out else (OUT / 'xem-3d' if args.view else OUT)
    if args.report_only:
        from report_tong_hop import export
        print(f"Báo cáo Excel: {export(json.loads((out / 'ket_qua_tong_hop.json').read_text(encoding='utf-8')), out)}", flush=True)
        return
    cfg = read_json(HERE / 'tong_hop_config.json')
    view_picking = cfg.get('view_picking') or {}
    overrides = {f'van_chuyen.{key}': value for key, value in view_picking.items()} if args.view else {}
    # A caller with its own fleet and station layout (File 32) keeps its own scenario.
    if any(item.startswith('van_chuyen.p1_agvs_per_floor=') for item in args.set):
        overrides = {}
    for item in args.set:
        key, _, raw = item.partition('=')
        try:
            overrides[key.strip()] = json.loads(raw)
        except json.JSONDecodeError:
            overrides[key.strip()] = raw
    days = int(args.days or (cfg.get('view_days', 1) if args.view else cfg['days']))
    view_speed = float(cfg.get('view_speed_multiplier', 10)) if args.view else None
    mods, dk, c = load_inputs(overrides)
    import gp_reference
    gp_reference.validate(cfg, mods)
    K = load_controller(c, mods, days, cfg['step_dt'], cfg['seed'], out, view_speed)
    import model_specs
    equipment = model_specs.load()
    model_specs.validate(equipment, K.C)
    K.C['equipment_specs'] = equipment
    K.C['measure_p1_walking'] = True
    if args.view:
        from finished_outbound import FinishedOutbound
        from manual_sorting import ManualSorting
        K.C['p1_visible_stock_only'] = not any(
            item.startswith('van_chuyen.p1_agvs_per_floor=') for item in args.set)
        K.FINISHED_OUTBOUND = FinishedOutbound(K)
        view_floor = int(cfg.get('view_floor') or 0)
        K.MANUAL_SORTING = ManualSorting(K, (view_floor,) if view_floor else (2, 3))
    K.C['p1_walk_speed_mps'] = .7
    from conveyor_usage import ConveyorUsage
    K.CONVEYOR_USAGE = ConveyorUsage(K.LG)
    from fefo_inventory import FEFOInventory
    K.stored = FEFOInventory(lambda: K.scheduler.time, float(c['cycle_duration_s']))
    # Outbound: an order calls out any pallet in stock, from the least busy storage level (fefo_window_days null);
    # a number of days keeps FEFO with that tolerance.
    K.C['fefo_window_days'] = float(cfg['fefo_window_days']) if cfg.get('fefo_window_days') is not None else 1e9
    gp_basis = gp_reference.snapshot(len(K.LG.P1_STATIONS), len(K.LG.floors()))
    from pallet_agv import PalletAGV
    K.Z05_TRANSPORT = PalletAGV(K, cfg['unpack_forklift_speed_mps'],
                               cfg['unpack_forklift_duty_hours'], cfg['unpack_forklift_charge_hours'])
    cap = cfg.get('suc_chua_kho_pallet')
    reachable_capacity = len(K.INITIAL_STOCK_SLOTS) * len(K.C['storage_levels'])
    K.MAX_STORED_INFLIGHT = min(int(cap), reachable_capacity) if cap else reachable_capacity
    import module_views
    rec = module_views.Recorder(K, float(c['cycle_duration_s']), days * float(c['cycle_duration_s']))
    print(f"Mô phỏng tổng{' (xem 3D, tua x' + format(view_speed, 'g') + ')' if view_speed else ''}: "
          f"{days} ngày x {c['cycle_duration_s'] / 3600:g} giờ. {c['inbound_trucks_per_day']} xe/ca, "
          f"pallet lẻ >10 đi {'kho' if str(c['odd_gt10_destination']).lower() == 'kho' else 'sorting'}, xuất {c['warehouse_outbound_target']} bóc hết/ca "
          f"(1/{c['z05_partial_return_every']} xuất tạm), tồn đầu {c['initial_outbound_pallets']}, P1 "
          f"{c.get('p1_cartons_per_station_per_shift') or 'liên tục'} thùng/trạm/ca"
          f"{', rack U2 ' + str(K.U2_PER_RACK) + ' thùng' if mods['van_chuyen'].get('u2_cartons_per_rack') else ''}, "
          f"U2 {c['u2_workers_per_station']} người/trạm ({c['u2_workers_per_station'] * len(K.LG.U2_WORKERS) * len(K.LG.floors())} người).", flush=True)
    t0 = time.perf_counter()
    loop = asyncio.new_event_loop()
    loop.set_exception_handler(lambda _l, _c: None)
    main = K.main
    if args.view:   # flows per area: web dashboard outside Gazebo (bang_dieu_khien.py) and/or boards in the scene
        async def main():
            tasks = []
            if cfg.get('view_bang_dieu_khien', True):
                import bang_dieu_khien
                tasks.append(bang_dieu_khien.install(K, int(cfg.get('view_bang_dieu_khien_cong', 8765)))[0])
            import bang_nang_suat      # number drums of the boards in the scene, when the scene has them
            tasks.append(bang_nang_suat.install(K))
            try:
                await K.main()
            finally:
                for task in tasks:
                    if task:
                        task.cancel()
    try:
        loop.run_until_complete(main())
    except KeyboardInterrupt:
        print('Dừng giữa chừng.', flush=True)
    except RuntimeError as exc:   # view: Gazebo window closed / unreachable -> report of the part that ran
        if not (args.view and 'Gazebo' in str(exc)):
            raise
        print(f'Mất kết nối Gazebo ({exc}): ghi báo cáo phần đã chạy.', flush=True)
    wall = time.perf_counter() - t0
    K.AN.save_route_caches()   # the process ends with os._exit (no atexit): keep the AGV routes for the next run
    elapsed = None
    if args.view and K.scheduler.time < days * float(c['cycle_duration_s']) - 1:
        elapsed = K.scheduler.time
        print(f'Xem 3D dừng ở {K.scheduler.time / 3600:.2f} giờ mô phỏng: báo cáo so với kế hoạch của phần đã chạy.', flush=True)
    done_days = max(1, min(days, int(K.scheduler.time // float(c['cycle_duration_s']) + 1e-9)))
    if elapsed is not None:
        elapsed = min(elapsed, done_days * float(c['cycle_duration_s']))
        if elapsed >= done_days * float(c['cycle_duration_s']) - 1:
            elapsed = None
    r = summarize(K, mods, dk, c, done_days, wall, elapsed)
    r['da_chay_s'] = K.scheduler.time
    r['dung_som'] = elapsed is not None
    r['co_so_gp'] = gp_basis
    r['model_specs'] = equipment
    r['conveyor_usage'] = K.CONVEYOR_USAGE.summarize(r['ky_danh_gia_s'])
    r['inventory_policy'] = K.stored.summarize(r['ky_danh_gia_s'])
    n_spots = sum(len(g) for g in K.UNPACK_SPOTS)
    r['z05_buffer'] = {'per_spot': K.Z05_WAITING_PER_SPOT, 'per_floor': K.Z05_WAITING_PER_SPOT * n_spots,
                       'max_waiting': {str(f): v for f, v in K.Z05_BUFFER_MAX.items()}}
    r['p1_walking'] = {'speed_mps': .7, 'within_carton_handle_time': True,
                        'records': [x for x in K.P1_WALK_RECORDS if x['end_s'] <= r['ky_danh_gia_s']]}
    r['diverter_cycles'] = sum(1 for e in K.events if e.get('state') == 'DIVERTER_CYCLE_END' and e.get('demo_time_s', 0) < r['ky_danh_gia_s'])
    r['base_config_snapshot'] = {key: K.C.get(key) for key in (
        'carton_specs', 'pallet_size', 'odd_pallet_size', 'storage_levels', 'output_levels',
        'trolley_capacity', 'agv_continuous_hours_max', 'agv_charge_hours_max')}
    r['nguon_luc'].append(K.Z05_TRANSPORT.resource(r['ky_danh_gia_s']))
    r['unpack_forklift'] = {'vehicles_per_floor': cfg['unpack_forklifts_per_floor'],
                            'chargers_per_floor': cfg['unpack_chargers_per_floor'],
                            'speed_mps': cfg['unpack_forklift_speed_mps'],
                            'duty_hours': cfg['unpack_forklift_duty_hours'],
                            'charge_hours': cfg['unpack_forklift_charge_hours'],
                            'records': K.Z05_TRANSPORT.records}
    r['nguong'] = float(cfg['dat_nguong_dap_ung'])
    r['ton_kho']['suc_chua'] = K.MAX_STORED_INFLIGHT
    r['warehouse_layout'] = {'source': K.LAYOUT.data['source'],
                             'rack_dimensions_m': K.LAYOUT.data['rack_dimensions_m'],
                             'rack_positions_per_level': len(K.LAYOUT.slots),
                             'reachable_capacity': reachable_capacity}
    # the 4 module reports, measured inside this run (overview sheets M1..M4 of the report)
    r['module_bao_cao'] = module_views.build(rec, K, mods, done_days, wall, r['ke_hoach'])
    out.mkdir(parents=True, exist_ok=True)
    (out / 'ket_qua_tong_hop.json').write_text(json.dumps(r, ensure_ascii=False, indent=1, default=str), encoding='utf-8')
    r = json.loads((out / 'ket_qua_tong_hop.json').read_text(encoding='utf-8'))   # same key types as --report-only (floor keys are text)
    from report_tong_hop import export
    print(f'Xong sau {wall / 60:.0f} phút máy. Báo cáo Excel: {export(r, out)}', flush=True)


if __name__ == '__main__':
    main()
    sys.stdout.flush()
    sys.stderr.flush()
    import os
    os._exit(0)
