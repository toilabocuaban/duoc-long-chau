"""Mô phỏng 3D riêng quy trình xuất thành phẩm (để giới thiệu cho khách hàng, File 34):
AGV lấy trolley thùng thành phẩm tại trạm picking (tầng 2-4) -> vào thang -> xuống tầng 1 -> chạy theo làn tới điểm
thả AGV của cửa dock -> hạ trolley; công nhân đẩy trolley vào ô tập kết của dock. AGV chạy liên tục.

    python3 xem_thanh_pham.py build     # dựng thanh_pham.sdf: chỉ nhà xưởng, trạm picking, thang, AGV / trolley thành phẩm, dock
    python3 xem_thanh_pham.py run       # điều khiển cảnh đang mở trong Gazebo (run-thanh_pham.sh)

Cùng vị trí trạm, thang, làn, cửa dock và cùng logic xe với File 31 (finished_outbound.py, cấu hình tong_hop_config.json:
view_picking, view_agv_thanh_pham_moi_thang). Khác File 31: không mô phỏng các khu khác; các trạm tầng 2-4 phát trolley
đầy đều TROLLEY_MOI_GIO chiếc / giờ (lần lượt từng trạm, xen kẽ tầng); xe tải lấy trolley đã tập kết mỗi XE_TAI_S giây
mô phỏng (thay cho "cuối ca") để ô tập kết không đầy.
    python3 xem_thanh_pham.py thu [giây]  # chạy không Gazebo, tua nhanh, đo số trolley tới dock mỗi giờ
"""
import asyncio
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
for _p in (ROOT, HERE.parent, HERE):
    sys.path.insert(0, str(_p))

SDF = HERE / 'thanh_pham.sdf'
TUA = 5.0                 # tốc độ tua (5 = 1 giây xem bằng 5 giây thực tế)
XE_TAI_S = 600.           # xe tải lấy trolley đã tập kết mỗi 10 phút mô phỏng
TROLLEY_MOI_GIO = 50      # trolley đầy phát ra đều theo thời gian (lần lượt các trạm, xen kẽ tầng)
TANG = (2, 3, 4)          # trạm picking của các tầng này gửi trolley xuống tầng 1
# camera ban đầu: phía nam, nhìn vào thang 1-2 và làn tầng 1 (người xem có thể xoay)
CAMERA = (-12, -30, 22, 0, .55, 1.95)

KEEP = re.compile(r'(site|ff\d?_\w+|cad_dock_apron|cad_rack_structure|cad_running_rails|shared_maintenance_grating|'
                  r'dock_staging_props|bien_ten_khu|logo_etek|truck_dock_\d+|finished_\w+|'
                  r'p\d_finishedtrolley_\d+_\d+|p\d_trolley_\d+_\d+|p\d_carton_[\d_]+)$')


def build():
    import build_tong_hop_world as B
    import view_common as VC
    import loose_goods as LG
    full = HERE / 'thanh_pham_full.sdf'
    B.SDF_PATH = full
    cfg = json.loads((HERE / 'tong_hop_config.json').read_text(encoding='utf-8'))
    B.build(0, float(cfg.get('view_ty_le_hang_moi_tang', .08)), float(cfg.get('view_ty_le_thung_dock_sorting', .3)),
            bool(cfg.get('view_gop_cong_nhan', True)), True, False)
    p1_workers = {f'op{LG.p1_worker_id(f, s)}' for f in LG.floors() for s in range(len(LG.P1_STATIONS))}
    kept = []
    for xml, name in VC.models(full.read_text(encoding='utf-8')):
        head = name.split('_')[0]
        if KEEP.match(name) or head in p1_workers or name.startswith('op991'):
            kept.append(xml)
    n = VC.write_world(SDF, 'Quy trinh xuat thanh pham', CAMERA, kept)
    full.unlink()
    print(f'Generated {SDF.name}: {n} models (quy trình xuất thành phẩm)', flush=True)


STATS = {'max_cho': 0}
TICKER = {}


def run(test_s=None):
    import view_common as VC
    import run_tong_hop as R
    if test_s:        # no Gazebo: the controller without transport, fast
        import inspect
        src = inspect.getsource(R.load_controller).replace(
            "sys.argv = ['controller.py', '--continuous', '--duration', dur]",
            f"sys.argv = ['controller.py', '--no-gz', '--continuous', '--duration', str({test_s})]")
        exec(src, R.__dict__)
    cfg = R.read_json(HERE / 'tong_hop_config.json')
    overrides = {f'van_chuyen.{k}': v for k, v in (cfg.get('view_picking') or {}).items()}
    mods, _dk, c = R.load_inputs(overrides)
    K = R.load_controller(c, mods, 1, cfg['step_dt'], cfg['seed'], HERE, 500. if test_s else TUA)
    K.C['speed_multiplier'] = 500. if test_s else TUA
    if test_s:
        K.ENTITY_IDS['-'] = 0
    from finished_outbound import FinishedOutbound, DOCKS, HIDDEN
    fo = FinishedOutbound(K)
    K.FINISHED_OUTBOUND = fo
    K._p1_carton_models = lambda floor, station: []      # the desks keep showing their cartons (next trolley filling)
    stations = [(f, s) for s in range(len(K.LG.P1_STATIONS)) for f in TANG]
    VC.stop_on_signals()

    gap = 3600. / TROLLEY_MOI_GIO

    async def jobs():
        k = 0
        while not K.STOP_REQUESTED:
            fo.jobs.put_nowait(stations[k % len(stations)])
            fo.stats['full_trolleys'] += 1
            STATS['max_cho'] = max(STATS['max_cho'], fo.jobs.qsize())
            k += 1
            await K.engine.until(k * gap)

    async def trucks():
        while not K.STOP_REQUESTED:
            await K.engine.until(K.scheduler.time + XE_TAI_S)
            gone = {}
            for slots in fo.occupied.values():
                for slot, name in list(slots.items()):
                    if name is not None:
                        gone[name] = HIDDEN
                        del slots[slot]
            if gone:
                K.send(gone)
                print(f'xe tải lấy {len(gone)} trolley thành phẩm (mô phỏng {K.scheduler.time / 60:.0f} phút)', flush=True)

    async def report():
        while not K.STOP_REQUESTED:
            h = int(K.scheduler.time / 3600 + 1e-6)      # the clock sums floats: 3599.9999999 is hour 1
            await K.engine.until((h + 1) * 3600)
            ev = [e for e in K.events if e.get('state') == 'FINISHED_AGV_DROPPED']
            n = sum(1 for e in ev if h * 3600 - 1e-6 < e['demo_time_s'] <= (h + 1) * 3600 + 1e-6)
            print(f'giờ {h + 1}: {n} trolley tới dock, chờ AGV tối đa {STATS["max_cho"]}, đang chờ {fo.jobs.qsize()}', flush=True)
            if not K.engine.running and not K.STOP_REQUESTED:
                t = TICKER.get('t')
                print('engine dừng:', getattr(K.engine, 'disconnect_reason', None), t and t.done() and t.exception(), flush=True)
                return
            if test_s and K.scheduler.time >= test_s:
                K.STOP_REQUESTED = True
                K.engine.running = False

    async def main():
        if not test_s:
            await VC.connect(K)
        K.engine.running = True
        TICKER['t'] = asyncio.create_task(K.engine.run())
        tasks = [TICKER['t']] + fo.start() + [asyncio.create_task(t()) for t in (jobs, trucks, report)]
        print(f'Quy trình xuất thành phẩm: {len(fo.lift_locks) * fo.per_lift} AGV, {TROLLEY_MOI_GIO} trolley/giờ, '
              f'{len(DOCKS)} điểm thả dock, tua x{K.C["speed_multiplier"]:g}', flush=True)
        await asyncio.gather(*tasks)

    loop = asyncio.new_event_loop()
    loop.set_exception_handler(lambda _l, _c: None)
    try:
        loop.run_until_complete(main())
    except KeyboardInterrupt:
        print('Dừng.', flush=True)


if __name__ == '__main__':
    if sys.argv[1] == 'thu':
        run(float(sys.argv[2]) if len(sys.argv) > 2 else 3 * 3600.)
    else:
        {'build': build, 'run': run}[sys.argv[1]]()
