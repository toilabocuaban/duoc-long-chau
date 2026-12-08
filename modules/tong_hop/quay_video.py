"""Cảnh và bộ điều khiển để quay video 3 công đoạn cho khách hàng (inbound, luu_tru, picking).

    python3 quay_video.py build <doan>            # dựng quay.sdf (có camera quay phim, không cần cửa sổ Gazebo)
    python3 quay_video.py run <doan> <thu_muc>    # chạy mô phỏng điều khiển cảnh, ghi số liệu trực tiếp so_lieu.json

inbound, luu_tru: cảnh mô phỏng tổng đủ 4 tầng, thông số hiện hành, không có bảng vận tốc.
picking: phương án 55 AGV, 5 trạm Bắc + 5 trạm Tây, tầng 4 (xem_3d_picking.py).
Quay: quay_phim.py. Ghép chữ và xuất mp4 (trên Windows): quay_ghep.py.
"""
import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
for _p in (ROOT, HERE.parent, HERE.parent / 'van_chuyen', HERE):
    sys.path.insert(0, str(_p))

SDF = HERE / 'quay.sdf'
FLOOR4 = ('picking', 'sorting_vc')      # filmed in the floor-4 scene of the 55-AGV solution
TOC_DO = 5.0            # simulated seconds per second of video
TOC_DO_KHOA = 2.5       # same, for the frame-by-frame recording (quay_khoa.py)
WIDTH, HEIGHT, FPS = 1280, 720, 20

PLUGIN = ('<plugin filename="gz-sim-sensors-system" name="gz::sim::systems::Sensors"><render_engine>ogre</render_engine>'
          '<background_color>.72 .76 .80</background_color></plugin>')
CAMERA = (f'<model name="filmcam"><static>true</static><pose>8 -50 45 0 .53 1.76</pose><link name="body">'
          f'<sensor name="cam" type="camera"><camera><horizontal_fov>1.15</horizontal_fov>'
          f'<image><width>{WIDTH}</width><height>{HEIGHT}</height><format>R8G8B8</format></image>'
          f'<clip><near>.3</near><far>500</far></clip></camera><always_on>1</always_on><update_rate>{FPS}</update_rate>'
          f'<topic>filmcam</topic></sensor></link></model>')


MARKER = ('<model name="moc"><static>true</static><pose>0 0 -60 0 0 0</pose><link name="body">'
          + ''.join(f'<visual name="m{i}"><pose>0 0 {z} 0 0 0</pose><geometry><box><size>{w} {w} .12</size></box></geometry>'
                    f'<material><ambient>1 .5 .05 1</ambient><diffuse>1 .5 .05 1</diffuse><emissive>.8 .35 0 1</emissive></material></visual>'
                    for i, (w, z) in enumerate(((.08, 0), (.2, .12), (.32, .24), (.44, .36), (.14, .52), (.14, .64), (.14, .76))))
          + '</link></model>')


def add_camera():
    s = SDF.read_text(encoding='utf-8')
    i = s.index('<scene>')
    s = s[:i] + PLUGIN + s[i:]
    SDF.write_text(s.replace('</world>', CAMERA + MARKER + '</world>'), encoding='utf-8')


def build(doan):
    import build_tong_hop_world as B
    B.SDF_PATH = SDF
    if doan in FLOOR4:
        import xem_3d_picking as X
        X.build(['--tang', '4'])
    else:
        cfg = B.json.loads((HERE / 'tong_hop_config.json').read_text(encoding='utf-8'))
        import bang_thong_so
        import bang_nang_suat
        import loose_goods as LG
        bang_thong_so.models = lambda floors, names: bang_nang_suat.models(LG, tuple(floors))     # boards per area
        n, _ = B.build(0, float(cfg.get('view_ty_le_hang_moi_tang', .08)), float(cfg.get('view_ty_le_thung_dock_sorting', .3)),
                       bool(cfg.get('view_gop_cong_nhan', True)), True, True)
        print(f'{n} models', flush=True)
    add_camera()


CARRIED = (('k04_stock_4_', 'rack'), ('k04_sku_4_', 'rack'), ('p1_trolley_4_', 'trolley'), ('k06_trolley_4_', 'trolley'),
           ('u1_rack_4_', 'u1_rack'), ('u1_trolley_4_', 'u1_trolley'))


def carried(K):
    """Floor-4 AGVs that are under a rack / trolley right now: [(agv, kind, x, y, z)]."""
    cells = {}
    for name, p in list(K.poses.items()):
        for prefix, kind in CARRIED:
            if name.startswith(prefix):
                cells.setdefault((round(p[0] * 2), round(p[1] * 2)), []).append((kind, p))
    out = []
    for name, p in list(K.poses.items()):
        if not name.startswith(('p1_agv_4_', 'u1_agv_4_')):
            continue
        cx, cy = round(p[0] * 2), round(p[1] * 2)
        near = [(abs(q[0] - p[0]) + abs(q[1] - p[1]), kind) for i in (-1, 0, 1) for j in (-1, 0, 1)
                for kind, q in cells.get((cx + i, cy + j), ()) if abs(q[2] - p[2]) < 1.]
        near = [n for n in near if n[0] < .15 and (name.startswith('u1') or not n[1].startswith('u1'))]
        if near:
            out.append((name, min(near)[1], round(p[0], 3), round(p[1], 3), round(p[2], 3)))
    return out


COUNTED = {'PICKUP_BAY_LOADED': 'buffer', 'PALLET_STORED': 'nhap', 'PALLET_EXIT_GATE': 'xuat',
           'PALLET_RETURNED_TO_STORAGE': 'hoan', 'LOOSE_PALLET_EMPTY': 'le', 'CARTON_WAITING_UNPACK': 'thungle',
           'CARTON_PLACED_ON_RACK': 'u1', 'UNPACK_SPOT': 'keo', 'U2_CARTON_PLACED_ON_RACK': 'u2'}


def run(doan, out):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    import run_tong_hop as R
    read = R.read_json

    def read_json(path):
        d = read(path)
        if Path(path).name == 'tong_hop_config.json':
            d.update(view_speed_multiplier=TOC_DO_KHOA if doan in FLOOR4 else TOC_DO, view_days=1)
        return d

    R.read_json = read_json
    load = R.load_controller
    state = {'i': 0, 'last': 0., 'seen': 0., 'u1_4': 0, 'doi_trolley': 0, **{k: 0 for k in COUNTED.values()}}

    def load_controller(*a, **k):
        K = load(*a, **k)
        flush = K._flush_tx

        def stats():
            for e in K.events[state['i']:]:
                key = COUNTED.get(e.get('state'))
                if key:
                    state[key] += 1
                if e.get('floor') == 4 and e.get('state') == 'CARTON_PLACED_ON_RACK':
                    state['u1_4'] += 1
                if e.get('floor') == 4 and e.get('state') == 'P1_FULL_TROLLEY_READY':
                    state['doi_trolley'] += 1
            state['i'] = len(K.events)
            d = {key: state[key] for key in COUNTED.values()}
            d['t'] = K.scheduler.time
            d['u1_4'], d['doi_trolley'] = state['u1_4'], state['doi_trolley']
            d['xe'] = sum(1 for tr in K.tracker.trucks.values() if tr.get('released_s') is not None)
            p4 = [v for (f, _), v in K.P1_STATE.items() if f == 4]
            d.update(p_thung=sum(v.get('cartons_packed', 0) for v in p4), p_hop=sum(v.get('visit_units', 0) for v in p4),
                     p_rack=sum(v.get('rack_swaps', 0) for v in p4))
            if doan in FLOOR4:
                return d
            tmp = out / 'so_lieu.tmp'
            tmp.write_text(json.dumps(d), encoding='utf-8')
            os.replace(tmp, out / 'so_lieu.json')

        def flush_and_count(batch):
            if doan in FLOOR4 and time.monotonic() - state['seen'] > .12:
                state['seen'] = time.monotonic()
                try:
                    tmp = out / 'vitri.tmp'
                    tmp.write_text(json.dumps(carried(K)), encoding='utf-8')
                    os.replace(tmp, out / 'vitri.json')
                except OSError:
                    pass
            if time.monotonic() - state['last'] > .5:
                state['last'] = time.monotonic()
                try:
                    stats()
                except OSError:
                    pass
            return flush(batch)

        if doan in FLOOR4:
            import quay_khoa
            K._flush_tx = quay_khoa.install(K, doan, out, flush, stats, carried)
        else:
            K._flush_tx = flush_and_count
        return K

    R.load_controller = load_controller
    report = out / 'bao_cao_do_dang'
    if doan in FLOOR4:
        import xem_3d_picking as X
        X.OUT = report
        X.run(True)
    else:
        import bang_thong_so
        import bang_nang_suat
        bang_thong_so.install = bang_nang_suat.install
        sys.argv = ['run_tong_hop.py', '--view', '--out', str(report)]
        R.main()
        os._exit(0)


if __name__ == '__main__':
    if sys.argv[1] == 'build':
        build(sys.argv[2])
    else:
        run(sys.argv[2], sys.argv[3])
