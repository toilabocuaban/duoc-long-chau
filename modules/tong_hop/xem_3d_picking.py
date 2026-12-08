"""Kịch bản xem 3D (file 32): toàn nhà máy như file 31, phương án 55 AGV picking với 5 trạm dãy Bắc + 5 trạm dãy
Tây mỗi tầng, vẫn tính traffic; bảng chỉ thể hiện năng suất theo khu (bang_nang_suat.py), không có thông số vận tốc.

Dùng đúng mô hình tổng (controller.py) với các thiết lập đã dùng trong báo cáo "picking 55 AGV 5 Bắc 5 Tây",
KHÔNG đổi cấu hình của lần chạy thường:
  * trạm = trạm số 0,1,2,3,4 (Bắc) và 7,8,9,10,11 (Tây) của bản vẽ; 55 AGV picking / tầng (bản vẽ giới hạn 14:
    nới riêng cho kịch bản này);
  * AGV chỉ sạc theo mức pin; giới hạn số xe đổi trolley cùng lúc mỗi dãy = số xe của dãy;
  * 3D: bỏ các trạm picking không dùng; rack đang chờ được vẽ cạnh trạm (vị trí giả định). Để đủ bộ nhớ, chỉ
    tầng 4 vẽ mọi rack hàng của Kho 04 thành model rời (thấy rack được chở đi); ở tầng 1..3 một số rack được AGV
    chở không hiện ra.

    python3 xem_3d_picking.py build [--tang 0]    # dựng tong_hop.sdf (0 = cả nhà, 1..4 = chỉ 1 tầng)
    python3 xem_3d_picking.py run                 # điều khiển cảnh đang mở trong Gazebo
    python3 xem_3d_picking.py fast                # chạy nhanh không 3D, chỉ báo cáo
"""
import asyncio
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
for _p in (ROOT, HERE.parent, HERE.parent / 'van_chuyen', HERE):
    sys.path.insert(0, str(_p))

N_AGV = 55
CAD = (0, 1, 2, 3, 4, 7, 8, 9, 10, 11)     # drawing stations in use (0..6 North row, 7..13 West row)
N_ST = len(CAD)
TANG = 0                                   # 0 = whole plant, all 4 floors (like file 31); 1..4 = that floor only
CHI_TIET = 4                               # floor whose Kho 04 stock racks are all movable (seen being carried)
OUT = ROOT / 'reports' / 'tong_hop' / 'xem-3d-55agv-5bac-5tay'

import bo_tri  # noqa: E402
import gp_reference  # noqa: E402

bo_tri.LIMITS['p1_agvs_per_floor'] = (1, N_AGV)
gp_reference.REFERENCE['picking_stations_per_floor'] = N_ST
_apply = bo_tri.apply


def _homes():
    """AGV i parks at a station; the AGVs over the stations in use."""
    return tuple(range(N_ST)) + tuple(int((i + .5) * N_ST / (N_AGV - N_ST)) for i in range(N_AGV - N_ST))


def apply(van_chuyen=None, sorting=None):
    if van_chuyen is not None:
        van_chuyen.update(p1_agvs_per_floor=N_AGV, p1_stations_per_floor=N_ST)
    result = _apply(van_chuyen, sorting)
    import four_floor_scene as FF          # keep the stations in use, before the controller is built
    if len(FF.P1_STATIONS) != N_ST:
        FF.P1_STATIONS[:] = [FF.P1_STATIONS[k] for k in CAD]          # each station keeps its 'row' mark
        for d in (FF.P1_CELL_MAP, FF.P1_STATION_CELLS):
            new = {i: d[k] for i, k in enumerate(CAD)}
            d.clear()
            d.update(new)
    import loose_goods as LG
    LG.P1_AGV_HOME_STATIONS = FF.P1_AGV_HOME_STATIONS = _homes()
    return result


bo_tri.apply = apply


def _renamed(xml, name, new):
    return xml.replace(f'<model name="{name}">', f'<model name="{new}">', 1), new


def build(argv):
    import build_tong_hop_world as B
    import loose_goods as LG
    import four_floor_scene as FF
    import bang_thong_so
    import bang_nang_suat
    cfg = B.json.loads((HERE / 'tong_hop_config.json').read_text(encoding='utf-8'))
    floor = int(argv[argv.index('--tang') + 1]) if '--tang' in argv else TANG
    assert floor == 0 or floor in LG.floors(), 'chọn 0 (cả nhà) hoặc 1 tầng 1..4'
    detail = (floor,) if floor else (CHI_TIET,)      # drawing every stock rack of 4 floors needs too much memory
    bang_thong_so.models = lambda floors, names: bang_nang_suat.models(LG, tuple(floors))   # output boards per area
    new_index = {old: i for i, old in enumerate(CAD)}      # warehouse.sdf is numbered as the drawing
    workers = {f'op{400 + f * 40 + old}': (f, old) for f in LG.floors() for old in range(14)}
    fit = B.fit_counts

    def fit_counts(scene):
        scene = fit(scene)
        static_cells, FF.K04_STATIC_STOCK_CELLS = FF.K04_STATIC_STOCK_CELLS, []
        floor_without_stock = FF.merge_boxes('ff_floor_roi_rack', FF.floor_common())
        FF.K04_STATIC_STOCK_CELLS = static_cells
        stock = FF.merge_boxes('ff_k04_rack_roi', FF.place(FF.loaded_rack_parts(), 0, 0, 0))
        out = []
        for xml, name in scene:
            if re.match(r'p1_(rack|med)_\d+_', name):
                continue            # the desk racks of the former rack-swap logic: visits bring Kho 04 racks instead
            m = re.match(r'(p1_(?:trolley|carton)_\d+_)(\d+)((?:_\d+)?)$', name)
            if m:
                if int(m.group(2)) not in new_index:
                    continue
                xml, name = _renamed(xml, name, f'{m.group(1)}{new_index[int(m.group(2))]}{m.group(3)}')
            head, _, part = name.partition('_')
            if head in workers:
                f, old = workers[head]
                if old not in new_index:
                    continue
                xml, name = _renamed(xml, name, f'op{400 + f * 40 + new_index[old]}_{part}')
            m = re.match(r'p1_agv_(\d+)_(\d+)$', name)
            if m:
                f, k = int(m.group(1)), int(m.group(2))
                x, y, z, yaw = LG.p1_rack_pose(f, LG.P1_AGV_HOME_STATIONS[k])
                yaw = -1.5707963 if FF.p1_row(LG.P1_AGV_HOME_STATIONS[k]) == 0 else 0.
                xml = re.sub(r'<pose>[^<]*</pose>', f'<pose>{x:g} {y:g} {z:g} 0 0 {yaw:g}</pose>', xml, count=1)
            m = re.match(r'ff(\d)_static$', name)
            if m:
                if int(m.group(1)) in detail:
                    xml = FF.model(name, (0, 0, LG.LEVELS[int(m.group(1)) - 1], 0), floor_without_stock)
            out.append((xml, name))
        movable = {(round(c['x'], 3), round(c['y'], 3)) for c in FF.K04_MOVABLE_STOCK_CELLS}
        for f in detail:
            for i, c in enumerate(FF.K04_STOCK_CELLS):
                if (round(c['x'], 3), round(c['y'], 3)) not in movable:      # name used by controller._p1_rack_for
                    name = f'k04_sku_{f}_{i}'
                    out.append((FF.model(name, (c['x'], c['y'], LG.LEVELS[f - 1], c.get('yaw', 0.)), stock), name))
        return out

    B.fit_counts = fit_counts
    floor_of = B.floor_of
    B.floor_of = lambda name, wf: (int(name.split('_')[2]) if name.startswith('k04_sku_') else floor_of(name, wf))
    n, total = B.build(floor, float(cfg.get('view_ty_le_hang_moi_tang', .08)), float(cfg.get('view_ty_le_thung_dock_sorting', .3)),
                       bool(cfg.get('view_gop_cong_nhan', True)), bool(cfg.get('view_bien_ten_khu', True)),
                       True)
    print(f'Generated {B.SDF_PATH.name}: {n} models, tầng {floor or "1..4"}, {N_AGV} AGV picking và {N_ST} trạm mỗi tầng', flush=True)


def run(view):
    import run_tong_hop as R
    load = R.load_controller

    def load_controller(*a, **k):
        K = load(*a, **k)
        assert len(K.LG.P1_STATIONS) == N_ST
        K.AGV_CONT_H_MIN = K.AGV_CONT_H_MAX = 100.0          # charge only when the battery is low
        for key, pool in K.P1_AGV_POOLS.items():
            K.P1_ROW_SEMAPHORES[key] = asyncio.Semaphore(max(4, len(pool.entries)))
        return K

    R.load_controller = load_controller
    import bang_thong_so
    import bang_nang_suat
    bang_thong_so.install = bang_nang_suat.install
    sys.argv = ['run_tong_hop.py', '--days', '1', '--out', str(OUT),
                '--set', f'van_chuyen.p1_agvs_per_floor={N_AGV}', '--set', f'van_chuyen.p1_stations_per_floor={N_ST}']
    if view:
        sys.argv.append('--view')
    R.main()
    sys.stdout.flush()
    import os
    os._exit(0)


if __name__ == '__main__':
    mode = sys.argv[1] if len(sys.argv) > 1 else 'build'
    if mode == 'build':
        build(sys.argv[2:])
    else:
        run(mode == 'run')
