"""Bảng sản lượng cạnh từng trạm picking trong cảnh 3D (xem_3d_picking.py): chỉ số liệu sản lượng, không có thông số
tốc độ. Chữ cố định + ống số quay, dùng lại cách dựng của bang_thong_so.py.

  Mỗi trạm : THÙNG đã đóng / kế hoạch ca, HỘP đã soạn / kế hoạch, LƯỢT RACK / kế hoạch, % so kế hoạch theo giờ.
  Cả tầng  : tổng 4 chỉ số trên.
  Các khâu : 1 biển toàn kho (docking, kho tự động, sorting) và 1 biển unpack của tầng đang vẽ.

  build side: models(floor, targets) -> SDF models; ghi bang_san_luong.json
  view side : install(K) -> coroutine quay ống số theo mô phỏng
"""
import json
import math
import re
import time
from pathlib import Path

import bang_thong_so as B

HERE = Path(__file__).resolve().parent
SPEC = HERE / 'bang_san_luong.json'
_board_models = B.models               # kept: xem_3d_picking.py replaces B.models by models() below


def _lines(title, key, targets, digits):
    out = [[('t', title)]]
    for label, k in (('THÙNG ', 'thung'), ('HỘP ', 'hop'), ('LƯỢT RACK ', 'rack')):
        out.append([('t', label), ('d', f'{k}:{key}', digits[k], 0), ('t', f' / {targets[k]}')])
    if key != 'tong':
        out.append([('t', 'NĂNG SUẤT '), ('d', f'gio:{key}', 4, 0), ('t', f' / {round(targets["hop"] / 7.5)} HỘP/GIỜ')])
    out.append([('t', 'SO KẾ HOẠCH THEO GIỜ '), ('d', f'pct:{key}', 3, 0), ('t', ' %')])
    return out


def _behind_plate(xml, front=-.008):
    """Walls of a drum housing end behind the front of the plate (built around y = 0): with big letters they would
    stick out and be seen as thin dark frames across the board."""
    if not re.search(r'name="bang_so_[^"]*_h[lrtd]"', xml):
        return xml
    pose = re.search(r'<pose>([^<]*)</pose>', xml).group(1).split()
    size = re.search(r'<size>([^<]*)</size>', xml).group(1).split()
    y, d = float(pose[1]), float(size[1])
    if y - d / 2 >= front:
        return xml
    back = y + d / 2
    pose[1], size[1] = f'{(front + back) / 2:.4f}', f'{back - front:.4f}'
    xml = re.sub(r'<pose>[^<]*</pose>', f'<pose>{" ".join(pose)}</pose>', xml, count=1)
    return re.sub(r'<size>[^<]*</size>', f'<size>{" ".join(size)}</size>', xml, count=1)


def _one(bid, pose, cap, lines):
    """One board built around the origin, then placed at pose = (x, y, z, yaw); returns (SDF models, live items)."""
    import sdf_parts
    specs, spec_file, merge = B.board_specs, B.SPEC, sdf_parts.merge_boxes
    tmp = HERE / '_bang_tam.json'
    B.board_specs, B.SPEC = (lambda floors, names: [(bid, 0., 0., 0., cap, lines)]), tmp
    sdf_parts.merge_boxes = lambda name, visuals: merge(f'{name}_sl_{bid}', [_behind_plate(v) for v in visuals])   # own mesh files per board
    try:
        made = _board_models((), [])
        live = json.loads(tmp.read_text(encoding='utf-8'))['live']
    finally:
        B.board_specs, B.SPEC, sdf_parts.merge_boxes = specs, spec_file, merge
        tmp.unlink(missing_ok=True)
    x, y, z, yaw = pose
    c, s = math.cos(yaw), math.sin(yaw)

    def place(p):
        return (x + c * p[0] - s * p[1], y + s * p[0] + c * p[1], z + p[2])
    out = []
    for i, xml in enumerate(made):
        p = [float(v) for v in re.search(r'<pose>([^<]*)</pose>', xml).group(1).split()]
        q = place(p[:3])
        xml = re.sub(r'<pose>[^<]*</pose>', f'<pose>{q[0]:.4f} {q[1]:.4f} {q[2]:.4f} 0 0 {yaw:.5f}</pose>', xml, count=1)
        if i == 0:
            xml = xml.replace('<model name="bang_thong_so">', f'<model name="bang_sl_{bid}">')
        out.append(xml)
    for item in live:
        item['poses'] = [list(place(p)) for p in item['poses']]
        item['yaw'] = yaw
    return out, live


# other stages: key -> (label, event counted, only the drawn floor); 'xe' counts released trucks of the tracker
WAREHOUSE = (('xe', 'XE TẢI DỠ XONG', None, False),
             ('buffer', 'PALLET TỚI BUFFER NHẬP', 'PICKUP_BAY_LOADED', False),
             ('nhap', 'NHẬP KHO · PALLET LÊN KỆ', 'PALLET_STORED', False),
             ('xuat', 'XUẤT KHO · PALLET RA CỔNG', 'PALLET_EXIT_GATE', False),
             ('hoan', 'HOÀN KHO · PALLET CẤT LẠI', 'PALLET_RETURNED_TO_STORAGE', False),
             ('le', 'SORTING · PALLET LẺ BỐC XONG', 'LOOSE_PALLET_EMPTY', False),
             ('thungle', 'SORTING · THÙNG TỚI 4 TẦNG', 'CARTON_WAITING_UNPACK', False))
UNPACK = (('u1', 'SAU SORTING · THÙNG UNPACK', 'CARTON_PLACED_ON_RACK', True),
          ('keo', 'PALLET KÉO KHỎI CỔNG', 'UNPACK_SPOT', True),
          ('u2', 'SAU XUẤT KHO · THÙNG UNPACK', 'U2_CARTON_PLACED_ON_RACK', True))


def picking_plan(LG):
    """Picking plan of one floor for one shift: cartons packed, medicine boxes picked, rack visits."""
    cfg = json.loads((HERE.parent / 'van_chuyen' / 'van_chuyen_config.json').read_text(encoding='utf-8'))
    boxes = float(cfg['storage_out_units_per_day']) / len(LG.floors())
    return {'thung': round(boxes / float(cfg['units_per_pack_carton'])), 'hop': round(boxes),
            'rack': round(float(cfg['p1_rack_visits_per_floor_per_shift']))}


def stage_plan(LG):
    """Plan of one shift for the other stages (same formulas as run_tong_hop.summarize), unpack figures per floor."""
    import run_tong_hop as R
    mods, _, c = R.load_inputs()
    kh, n = mods['kho'], len(LG.floors())
    gt10_kho = str(c['odd_gt10_destination']).lower() == 'kho'
    gt10, lt10 = int(c['warehouse_inbound_odd_gt10_target']), int(c['warehouse_inbound_odd_lt10_target'])
    pallets_in = int(c['warehouse_inbound_target']) + (gt10 if gt10_kho else 0)
    full, every = int(kh['outbound_full_per_shift']), int(kh['partial_every'])
    out = int(round(full * every / (every - 1))) if every > 1 else full
    loose = lt10 + (0 if gt10_kho else gt10)
    cartons = loose * int(c['fixed_cartons_per_pallet'])
    u2 = full * int(kh['z05_cartons_per_pallet']) + (out - full) * int(kh['z05_partial_unpack_cartons'])
    return {'xe': int(c['inbound_trucks_per_day']), 'buffer': pallets_in, 'nhap': pallets_in, 'xuat': out, 'hoan': out - full,
            'le': loose, 'thungle': cartons, 'u1': round(cartons / n), 'keo': round(out / n), 'u2': round(u2 / n)}


def _stage_lines(title, stages, plan):
    out = [[('t', title)]]
    for key, label, _, _ in stages:
        out.append([('t', label + '  '), ('d', f'khau:{key}', len(str(plan[key])), 0), ('t', f' / {plan[key]}')])
    return out


def models(floor, targets, plan):
    """targets: kế hoạch 1 trạm / ca {'thung', 'hop', 'rack'}; plan: kế hoạch 1 ca của từng khâu {key: số}."""
    import loose_goods as LG
    import four_floor_scene as FF
    z = LG.LEVELS[floor - 1]
    out, live, count = [], [], {0: 0, 1: 0}
    for s in range(len(LG.P1_STATIONS)):
        row = FF.p1_row(s)
        count[row] += 1
        rx, ry = LG.p1_rack_pose(floor, s)[:2]
        pose = (rx, 48.75, z + 2.7, 0.) if row == 0 else (-48.95, ry, z + 2.7, math.pi / 2)
        title = f'TRẠM {s + 1} · DÃY {"BẮC" if row == 0 else "TÂY"}'
        made, items = _one(f't{floor}s{s}', pose, .15, _lines(title, str(s), targets, {'thung': 3, 'hop': 5, 'rack': 3}))
        out += made
        live += items
    total = {k: v * len(LG.P1_STATIONS) for k, v in targets.items()}
    made, items = _one(f't{floor}tong', (-31., 49.3, z + 6.4, 0.), .30,
                       _lines(f'TẦNG {floor} · SẢN LƯỢNG PICKING', 'tong', total, {'thung': 4, 'hop': 6, 'rack': 4}))
    out += made
    live += items
    for bid, x, title, stages in (('kho', -40.4, 'TOÀN KHO · NHẬP XUẤT TRONG CA', WAREHOUSE),
                                  ('unpack', -13.6, f'TẦNG {floor} · UNPACK TRONG CA', UNPACK)):
        made, items = _one(f't{floor}{bid}', (x, 49.3, z + 7.2 if bid == 'kho' else z + 6.4, 0.), .22,
                           _stage_lines(title, stages, plan))
        out += made
        live += items
    SPEC.write_text(json.dumps({'floor': floor, 'stations': len(LG.P1_STATIONS), 'targets': targets, 'live': live},
                               ensure_ascii=False, indent=1), encoding='utf-8')
    return out


def install(K, period_s=1.0, min_real_gap_s=.4):
    """Start the coroutine that rolls the drums (inside the running event loop of a --view run)."""
    if not SPEC.exists():
        return None
    spec = json.loads(SPEC.read_text(encoding='utf-8'))
    floor, n, targets, live = spec['floor'], spec['stations'], spec['targets'], spec['live']
    S = float(K.C.get('cycle_duration_s', 28800))
    window = S - float(K.C.get('last_order_before_end_s') or 0)     # rack visits are released over this part of a shift
    import asyncio

    def read(s):
        st = K.P1_STATE[(floor, s)]
        return {'thung': st.get('cartons_packed', 0), 'hop': st.get('visit_units', 0), 'rack': st.get('rack_swaps', 0)}

    counted = {e: (key, here) for key, _, e, here in WAREHOUSE + UNPACK if e}
    stage = {key: 0 for key, _, _, _ in WAREHOUSE + UNPACK}

    async def run():
        ev_i, stage_shift = 0, 0
        shift, base = 0, {s: {'thung': 0, 'hop': 0, 'rack': 0} for s in range(n)}
        shown, last_real, t_prev = {}, 0., K.scheduler.time
        while True:
            await K.engine.until(K.scheduler.time + period_s)
            t = K.scheduler.time
            if t - t_prev < period_s * .5:      # engine stopped (end of run): do not spin
                await asyncio.sleep(.2)
                continue
            t_prev = t
            now = time.monotonic()
            if now - last_real < min_real_gap_s:
                continue
            last_real = now
            if int(t // S) != shift:           # figures are per shift
                shift, base = int(t // S), {s: read(s) for s in range(n)}
            vals, total = {}, {'thung': 0, 'hop': 0, 'rack': 0}
            share = max(1e-3, min(1., (t - shift * S) / window))
            for s in range(n):
                cur = {k: v - base[s][k] for k, v in read(s).items()}
                for k, v in cur.items():
                    vals[f'{k}:{s}'] = v
                    total[k] += v
                vals[f'pct:{s}'] = 100 * cur['hop'] / (targets['hop'] * share)
                vals[f'gio:{s}'] = cur['hop'] / (share * window / 3600)
            for k, v in total.items():
                vals[f'{k}:tong'] = v
            vals['pct:tong'] = 100 * total['hop'] / (targets['hop'] * n * share)
            if int(t // S) != stage_shift:
                stage_shift = int(t // S)
                stage.update(dict.fromkeys(stage, 0))
            events = K.events
            for e in events[ev_i:]:
                hit = counted.get(e.get('state'))
                if hit and int(e['demo_time_s'] // S) == stage_shift and (not hit[1] or e.get('floor') == floor):
                    stage[hit[0]] += 1
            ev_i = len(events)
            stage['xe'] = sum(1 for tr in K.tracker.trucks.values()
                              if tr.get('released_s') is not None and int(tr['released_s'] // S) == stage_shift)
            vals.update({f'khau:{k}': v for k, v in stage.items()})
            batch = {}
            for it in live:
                nd = len(it['models'])
                digits = str(min(int(round(vals.get(it['key'], 0))), 10 ** nd - 1)).zfill(nd)
                for name, pose, ch in zip(it['models'], it['poses'], digits):
                    if shown.get(name) != ch:
                        shown[name] = ch
                        batch[name] = (pose[0], pose[1], pose[2], int(ch) * B.STEP, 0., it['yaw'])
            if batch:
                K._flush_tx(batch)

    return asyncio.get_event_loop().create_task(run())
