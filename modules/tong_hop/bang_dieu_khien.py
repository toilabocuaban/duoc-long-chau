"""Bảng điều khiển lưu lượng của File 31 (xem 3D): một trang web ngoài Gazebo, thay cho các bảng số trong cảnh 3D.

Trong lúc run_tong_hop.py --view chạy, install(K) mở một máy chủ web nhỏ (luồng phụ, không chặn mô phỏng):
  http://localhost:8765        trang dashboard (cập nhật mỗi giây, không cần internet)
  http://localhost:8765/du_lieu số liệu JSON
Số liệu: cùng cách đếm với các bảng năng suất cũ (bang_nang_suat.Counts) và cùng kế hoạch ca với báo cáo
(bang_san_luong.stage_plan / picking_plan): số đã làm trong ca hiện tại / kế hoạch cả ca, trung bình mỗi giờ.
WSL2 chuyển tiếp localhost sang Windows, nên trình duyệt Windows mở được trang (run-tong_hop.sh tự mở).
"""
import asyncio
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import bang_nang_suat as N
import bang_san_luong as S

HERE = Path(__file__).resolve().parent
PAGE = HERE / 'bang_dieu_khien.html'

STATE = {'json': b'{}'}


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.startswith('/du_lieu'):
            body, kind = STATE['json'], 'application/json; charset=utf-8'
        elif self.path in ('/', '/index.html'):
            body, kind = PAGE.read_bytes(), 'text/html; charset=utf-8'
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header('Content-Type', kind)
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):       # quiet console
        pass


def serve(port):
    """Start the web server on the first free port from `port`; returns the port used."""
    for p in range(port, port + 10):
        try:
            srv = ThreadingHTTPServer(('0.0.0.0', p), _Handler)
        except OSError:
            continue
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        return p
    raise OSError(f'Không mở được cổng {port}..{port + 9} cho bảng điều khiển')


def snapshot(K, counts, plan, picking, history):
    v = counts.values()
    shift_s = float(K.C.get('cycle_duration_s', 28800))
    t = K.scheduler.time
    floors = list(K.LG.floors())
    n = len(floors)
    elapsed = t - (t // shift_s) * shift_s
    hours = max(.05, elapsed / 3600)

    def item(key, label, unit, total_plan, done=None):
        done = v.get(key, 0) if done is None else done
        return {'key': key, 'ten': label, 'don_vi': unit, 'da_lam': round(done), 'ke_hoach': total_plan,
                'moi_gio': round(done / hours, 1)}
    u1 = sum(v.get(f'u1:{f}', 0) for f in floors)
    u2 = sum(v.get(f'u2:{f}', 0) for f in floors)
    keo = sum(v.get(f'keo:{f}', 0) for f in floors)
    khu = [
        {'nhom': 'INBOUND', 'ten': 'Dock nhận hàng', 'mau': '#38bdf8', 'chi_so': [
            item('xe', 'Xe tải dỡ xong', 'xe', plan['xe']),
            item('buffer', 'Pallet tới buffer nhập kho', 'pallet', plan['buffer']),
            item('le_toi', 'Pallet lẻ tới sorting', 'pallet', plan['le'])]},
        {'nhom': 'KHO TỰ ĐỘNG', 'ten': 'Nhập kho', 'mau': '#a78bfa', 'chi_so': [
            item('nhap', 'Pallet nhập lên kệ', 'pallet', plan['nhap'])]},
        {'nhom': 'KHO TỰ ĐỘNG', 'ten': 'Xuất kho', 'mau': '#f472b6', 'chi_so': [
            item('xuat', 'Pallet xuất ra cổng tầng', 'pallet', plan['xuat']),
            item('hoan', 'Pallet hoàn kho', 'pallet', plan['hoan'])]},
        {'nhom': 'SORTING', 'ten': 'Bốc hàng lẻ', 'mau': '#fbbf24', 'chi_so': [
            item('le', 'Pallet lẻ bóc xong', 'pallet', plan['le']),
            item('thungle', 'Thùng tới 4 tầng', 'thùng', plan['thungle'])]},
        {'nhom': 'KHU 4 TẦNG', 'ten': 'Unpack sau sorting', 'mau': '#34d399', 'chi_so': [
            item('u1', 'Thùng unpack', 'thùng', plan['u1'] * n, u1)]},
        {'nhom': 'KHU 4 TẦNG', 'ten': 'Unpack sau xuất kho', 'mau': '#2dd4bf', 'chi_so': [
            item('keo', 'Pallet tới trạm', 'pallet', plan['keo'] * n, keo),
            item('u2', 'Thùng unpack', 'thùng', plan['u2'] * n, u2)]},
        {'nhom': 'KHU 4 TẦNG', 'ten': 'Picking & đóng gói', 'mau': '#fb923c', 'chi_so': [
            item('p_thung', 'Thùng đóng gói', 'thùng', picking['thung'] * n),
            item('p_hop', 'Hộp thuốc đã soạn', 'hộp', picking['hop'] * n),
            item('p_rack', 'Lượt rack ra trạm', 'lượt', picking['rack'] * n)]},
    ]
    tang = [{'tang': f,
             'thung_toi': round(v.get(f'tang:{f}', 0)), 'u1': round(v.get(f'u1:{f}', 0)),
             'keo': round(v.get(f'keo:{f}', 0)), 'u2': round(v.get(f'u2:{f}', 0)),
             'xuat_ra_tang': round(v.get(f'ra:{f}', 0)),
             'p_thung': round(v.get(f'p_thung:{f}', 0)), 'p_hop': round(v.get(f'p_hop:{f}', 0)),
             'p_pct': round(v.get(f'p_pct:{f}', 0), 1)} for f in floors]
    ke_hoach_tang = {'thung_toi': plan['u1'], 'u1': plan['u1'], 'keo': plan['keo'], 'u2': plan['u2'],
                     'p_thung': picking['thung'], 'p_hop': picking['hop']}
    minute = int(elapsed // 60)
    if not history or history[-1]['phut'] != minute:
        if history and minute < history[-1]['phut']:      # a new shift
            history.clear()
        history.append({'phut': minute})
    history[-1].update(nhap=v.get('nhap', 0), xuat=v.get('xuat', 0), thungle=v.get('thungle', 0),
                       u1=u1, u2=u2, p_thung=v.get('p_thung', 0))
    return {'thoi_gian_s': round(elapsed, 1), 'ca': int(t // shift_s) + 1, 'do_dai_ca_s': shift_s,
            'tua': float(K.C.get('speed_multiplier', 1)), 'khu': khu, 'tang': tang, 'ke_hoach_tang': ke_hoach_tang,
            'lich_su': history, 'ke_hoach_lich_su': {'nhap': plan['nhap'], 'xuat': plan['xuat'], 'thungle': plan['thungle'],
                                                     'u1': plan['u1'] * n, 'u2': plan['u2'] * n, 'p_thung': picking['thung'] * n},
            'cap_nhat': time.strftime('%H:%M:%S')}


def install(K, port=8765, period_s=1.0, min_real_gap_s=.5):
    """Start the dashboard for the running controller K; returns (asyncio task, port)."""
    plan, picking = S.stage_plan(K.LG), S.picking_plan(K.LG)
    if K.C.get('p1_rack_visits_per_floor_per_shift'):       # File 31 runs its own picking scenario (view_picking)
        picking['rack'] = round(float(K.C['p1_rack_visits_per_floor_per_shift']))
    counts = N.Counts(K, picking)
    history = []
    port = serve(port)
    print(f'Bảng điều khiển lưu lượng: http://localhost:{port}', flush=True)

    async def run():
        last_real, t_prev = 0., -1.
        while True:
            await K.engine.until(K.scheduler.time + period_s)
            t = K.scheduler.time
            if t - t_prev < period_s * .5:          # engine stopped (end of run): keep the last figures, do not spin
                await asyncio.sleep(.5)
                continue
            t_prev = t
            if time.monotonic() - last_real < min_real_gap_s:
                continue
            last_real = time.monotonic()
            try:
                STATE['json'] = json.dumps(snapshot(K, counts, plan, picking, history), ensure_ascii=False).encode('utf-8')
            except Exception as exc:                # never stop the simulation for the dashboard
                STATE['json'] = json.dumps({'loi': str(exc)}).encode('utf-8')

    return asyncio.get_event_loop().create_task(run()), port
