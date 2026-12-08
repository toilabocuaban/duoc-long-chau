"""Bảng năng suất theo KHU của cảnh 3D (file 32 và cảnh quay video), đặt ở vị trí tương tự bảng thiết bị của file 31:
chỉ có số liệu sản lượng trong ca (đã làm, kế hoạch, trung bình mỗi giờ), không có thông số vận tốc và không có
bảng ở từng trạm. Nhập kho đặt tại cổng nhập, xuất / hoàn kho đặt tại cổng xuất.

  build side: models(LG, floors) -> SDF models; ghi bang_nang_suat.json
  view side : install(K) -> coroutine quay ống số theo mô phỏng
"""
import json
import math
import time
from collections import Counter
from pathlib import Path

import bang_san_luong as S
import bang_thong_so as B

HERE = Path(__file__).resolve().parent
SPEC = HERE / 'bang_nang_suat.json'


def T(text):
    return ('t', text)


def D(key, digits):
    return ('d', key, digits, 0)


def specs(LG, floors):
    """Boards: (id, (x, y, z, yaw), letter height, lines)."""
    plan = S.stage_plan(LG)             # same figures as the report of the mô phỏng tổng
    n = len(LG.floors())
    units = S.picking_plan(LG)          # picking plan of one floor
    out = [
        ('dock', (-26., -12.2, 7.6, 0.), .34, [
            [T('INBOUND · DOCK NHẬN HÀNG')],
            [T('XE TẢI DỠ XONG '), D('xe', 2), T(f' / {plan["xe"]}')],
            [T('PALLET TỚI BUFFER NHẬP '), D('buffer', 3), T(f' / {plan["buffer"]}')],
            [T('PALLET LẺ TỚI SORTING '), D('le_toi', 3), T(f' / {plan["le"]}')]]),
        ('congnhap', (29.3, -1.6, 7.4, 0.), .34, [
            [T('CỔNG NHẬP KHO (INBOUND)')],
            [T('PALLET NHẬP LÊN KỆ '), D('nhap', 3), T(f' / {plan["nhap"]}')],
            [T('CỔNG NHẬP 1 '), D('lift_in:in_lift_0', 3), T('   CỔNG NHẬP 2 '), D('lift_in:in_lift_1', 3)],
            [T('TRUNG BÌNH '), D('h:nhap', 3), T(' PALLET / GIỜ')]]),
        ('congxuat', (1.5, 29.2, 24.4, 0.), .46, [
            [T('CỔNG XUẤT KHO (OUTBOUND)')],
            [T('PALLET XUẤT RA CỔNG '), D('xuat', 3), T(f' / {plan["xuat"]}')],
            [T('PALLET HOÀN KHO '), D('hoan', 3), T(f' / {plan["hoan"]}')],
            [T('TẦNG 1 '), D('ra:1', 3), T('  TẦNG 2 '), D('ra:2', 3)],
            [T('TẦNG 3 '), D('ra:3', 3), T('  TẦNG 4 '), D('ra:4', 3)],
            [T('TRUNG BÌNH '), D('h:xuat', 3), T(' PALLET / GIỜ')]]),
        ('sortle', (-9.4, -2.6, 3.5, 0.), .18, [
            [T('SORTING · BỐC HÀNG LẺ')],
            [T('PALLET BỐC XONG '), D('le', 3), T(f' / {plan["le"]}')],
            [T('THÙNG TỚI 4 TẦNG '), D('thungle', 4), T(f' / {plan["thungle"]}')],
            [T('TRUNG BÌNH '), D('h:thungle', 4), T(' THÙNG / GIỜ')]]),
    ]
    for f in floors:
        z = LG.LEVELS[f - 1] + 1.95          # under the area signs (bien_ten.py, 3.2 m)
        out += [
            (f'sort{f}', (-26.5, 3.4, z, 0.), .13, [
                [T(f'T{f} · SORTING')],
                [T('THÙNG TỚI TẦNG '), D(f'tang:{f}', 4), T(f' / {plan["u1"]}')],
                [T('TRUNG BÌNH '), D(f'h:tang:{f}', 4), T(' THÙNG / GIỜ')]]),
            (f'u1_{f}', (-18.5, 11.6, z, 0.), .13, [
                [T(f'T{f} · UNPACK BOX SAU SORTING')],
                [T('THÙNG UNPACK '), D(f'u1:{f}', 4), T(f' / {plan["u1"]}')],
                [T('TRUNG BÌNH '), D(f'h:u1:{f}', 4), T(' THÙNG / GIỜ')]]),
            (f'u2_{f}', (-12.5, 21.6, z, 0.), .12, [
                [T(f'T{f} · UNPACK SAU XUẤT KHO')],
                [T('PALLET TỚI TRẠM '), D(f'keo:{f}', 3), T(f' / {plan["keo"]}')],
                [T('THÙNG UNPACK '), D(f'u2:{f}', 4), T(f' / {plan["u2"]}')],
                [T('TRUNG BÌNH '), D(f'h:u2:{f}', 4), T(' THÙNG / GIỜ')]]),
            (f'p1_{f}', (-32.5, 25.6, z, 0.), .13, [
                [T(f'T{f} · PICKING')],
                [T('THÙNG ĐÓNG GÓI '), D(f'p_thung:{f}', 4), T(f' / {units["thung"]}')],
                [T('HỘP ĐÃ SOẠN '), D(f'p_hop:{f}', 6), T(f' / {units["hop"]}')],
                [T('SO KẾ HOẠCH THEO GIỜ '), D(f'p_pct:{f}', 3), T(' %')]]),
        ]
    out.append(('picking', (-33., 49.3, LG.LEVELS[floors[-1] - 1] + 6.6, 0.), .34, [
        [T('KHU PICKING · TỔNG 4 TẦNG')],
        [T('THÙNG ĐÓNG GÓI '), D('p_thung', 5), T(f' / {units["thung"] * n}')],
        [T('HỘP ĐÃ SOẠN '), D('p_hop', 6), T(f' / {units["hop"] * n}')],
        [T('LƯỢT RACK RA TRẠM '), D('p_rack', 5), T(f' / {units["rack"] * n}')],
        [T('SO KẾ HOẠCH THEO GIỜ '), D('p_pct', 3), T(' %')]]))
    return out


def models(LG, floors):
    out, live = [], []
    boards = specs(LG, floors)
    for bid, pose, cap, lines in boards:
        made, items = S._one(f'ns_{bid}', pose, cap, lines)
        out += made
        live += items
    units = S.picking_plan(LG)
    SPEC.write_text(json.dumps({'live': live, 'picking': units}, ensure_ascii=False), encoding='utf-8')
    print(f'bảng năng suất theo khu: {len(boards)} bảng, {sum(len(i["models"]) for i in live)} ống số', flush=True)
    return out


class Counts:
    """Figures of the current shift, from the events and the tracker of the running simulation."""

    def __init__(self, K, picking):
        self.K, self.i, self.shift, self.c = K, 0, 0, Counter()
        self.picking, self.base_shift, self.base = picking, 0, {}

    def values(self):
        K = self.K
        S_ = float(K.C.get('cycle_duration_s', 28800))
        t = K.scheduler.time
        if int(t // S_) != self.shift:
            self.shift, self.c = int(t // S_), Counter()
        c = self.c
        events = K.events
        for e in events[self.i:]:
            if int(e.get('demo_time_s', 0) // S_) != self.shift:
                continue
            st, floor = e.get('state'), e.get('floor')
            if st == 'PICKUP_BAY_LOADED':
                c['buffer'] += 1
            elif st == 'LOOSE_PALLET_ON_SPOT':
                c['le_toi'] += 1
            elif st == 'LOOSE_PALLET_EMPTY':
                c['le'] += 1
            elif st == 'CARTON_WAITING_UNPACK':
                c[f'tang:{floor}'] += 1
                c['thungle'] += 1
            elif st == 'CARTON_PLACED_ON_RACK':
                c[f'u1:{floor}'] += 1
            elif st == 'PALLET_STORED':
                c['nhap'] += 1
            elif st == 'OUTPUT_LIFT_TO_FLOOR':
                c[f'ra:{floor}'] += 1
            elif st == 'PALLET_EXIT_GATE':
                c['xuat'] += 1
            elif st == 'PALLET_RETURNED_TO_STORAGE':
                c['hoan'] += 1
            elif st == 'UNPACK_SPOT':
                c[f'keo:{floor}'] += 1
            elif st == 'U2_CARTON_PLACED_ON_RACK':
                c[f'u2:{floor}'] += 1
        self.i = len(events)
        v = dict(c)
        v['xe'] = sum(1 for tr in K.tracker.trucks.values()
                      if tr.get('released_s') is not None and int(tr['released_s'] // S_) == self.shift)
        for lid, lf in K.tracker.lifts.items():       # counters of the tracker run over all shifts (views run one)
            v[f'lift_in:{lid}'] = lf['inbound_count']
        now = {}
        for (f, _), st in K.P1_STATE.items():
            for key, field in (('p_thung', 'cartons_packed'), ('p_hop', 'visit_units'), ('p_rack', 'rack_swaps')):
                now[f'{key}:{f}'] = now.get(f'{key}:{f}', 0) + st.get(field, 0)
        if self.base_shift != self.shift:             # station counters are cumulative: figures are per shift
            self.base_shift, self.base = self.shift, dict(now) if self.shift else {}
        for key, val in now.items():
            v[key] = val - self.base.get(key, 0)
        for key in ('p_thung', 'p_hop', 'p_rack'):
            v[key] = sum(v.get(f'{key}:{f}', 0) for f in K.LG.floors())
        window = S_ - float(K.C.get('last_order_before_end_s') or 0)     # rack visits are released over this part
        share = max(1e-3, min(1., (t - self.shift * S_) / window))
        for f in K.LG.floors():
            v[f'p_pct:{f}'] = 100 * v.get(f'p_hop:{f}', 0) / (self.picking['hop'] * share)
        v['p_pct'] = 100 * v['p_hop'] / (self.picking['hop'] * len(K.LG.floors()) * share)
        hours = max(.05, (t - self.shift * S_) / 3600)
        for key in ['nhap', 'xuat', 'thungle'] + [f'{a}:{f}' for a in ('tang', 'u1', 'u2') for f in K.LG.floors()]:
            v['h:' + key] = v.get(key, 0) / hours
        return v


def install(K, period_s=1.0, min_real_gap_s=.4):
    if not SPEC.exists():
        return None
    spec = json.loads(SPEC.read_text(encoding='utf-8'))
    live = spec['live']
    counts = Counts(K, spec['picking'])
    import asyncio

    async def run():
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
            vals = counts.values()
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
