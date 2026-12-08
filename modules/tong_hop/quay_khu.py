"""Quay video từng khu, mỗi video một góc nhìn (kiểu dock1.mp4: 1540x960, 25 hình/giây, không chữ, camera trôi chậm).

    bash run-quay_khu.sh <khu> <thu_muc> [--thu]      # --thu: chỉ chụp 3 ảnh (đầu / giữa / cuối) để duyệt góc máy
    python quay_khu.py ghep <thu_muc>/<khu> <file.mp4>   # (Windows, cần ffmpeg) ghép khung hình thành mp4
<khu> có thể là danh sách cách nhau bằng dấu phẩy: quay lần lượt trong một lần chạy (khung thời gian không chồng nhau).

Cảnh: mô phỏng tổng đủ 4 tầng như File 31 (run_tong_hop.py --view, cùng cấu hình). Quay từng khung: mô phỏng dừng chờ
camera chụp xong mỗi khung nên video luôn mượt. Mô phỏng tất định (PYTHONHASHSEED=0), nên thời điểm bắt đầu của mỗi
khu (BAT_DAU) chọn từ lần chạy thử không hình (tools/quay/do_tham.py) vẫn đúng khi quay.
Mỗi khung = 0,05 s x TUA giây mô phỏng; ở 25 hình/giây video chạy nhanh 1,25 x TUA lần thời gian thật.
"""
import json
import math
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
for _p in (ROOT, HERE.parent, HERE.parent / 'van_chuyen', HERE):
    sys.path.insert(0, str(_p))

WIDTH, HEIGHT, FPS = 1540, 960, 25
TUA = 2.0               # view_speed_multiplier: 0,1 s mô phỏng mỗi khung (cùng bước tính 0,1 s với lần chạy thử)
F2, F3, F4 = 4.5, 9.0, 13.5

# khu -> tên, giây mô phỏng bắt đầu, giây video, camera (vị trí đầu, điểm nhìn đầu, vị trí cuối, điểm nhìn cuối)
# hoặc 'theo': bám theo AGV thành phẩm. Góc và thời điểm chọn bằng tools/quay/chon_goc.py từ lần chạy thử.
KHU = {}


def camera_sdf():
    return (f'<model name="filmcam"><static>true</static><pose>0 0 -80 0 .5 0</pose><link name="body">'
            f'<sensor name="cam" type="camera"><camera><horizontal_fov>1.15</horizontal_fov>'
            f'<image><width>{WIDTH}</width><height>{HEIGHT}</height><format>R8G8B8</format></image>'
            f'<clip><near>.2</near><far>400</far></clip></camera><always_on>1</always_on><update_rate>{FPS}</update_rate>'
            f'<topic>filmcam</topic></sensor></link></model>')


def load_khu():
    """KHU from khu_quay.json next to this file (written by tools/quay/chon_goc.py, editable by hand)."""
    p = HERE / 'khu_quay.json'
    KHU.update(json.loads(p.read_text(encoding='utf-8')))
    return KHU


def build():
    import quay_video as QV
    QV.CAMERA = camera_sdf()
    QV.build('khu')            # full 4-floor scene + camera (not one of the floor-4 scenes)


def ease(q):
    return q * q * (3 - 2 * q) * .6 + q * .4


def install(K, khus, out, flush, test):
    """Frame-by-frame filming inside the controller (adapted from quay_khoa.py). khus: khu names filmed one after the
    other in one run (sorted by start time; their windows must not overlap), frames in out/<khu>/khung."""
    import quay_khoa as QK
    import quay_phim as P
    from gz.msgs10.boolean_pb2 import Boolean
    from gz.msgs10.pose_v_pb2 import Pose_V
    from gz.transport13 import Node

    khus = sorted(khus, key=lambda k: float(KHU[k]['bat_dau']))
    shot = {}
    node = Node()
    grabber = [None]
    clock = QK._Clock()
    K.time = clock
    pend, meta, sent = {}, [], [0.]
    began = time.monotonic()

    def sync():
        sent[0] = time.monotonic()
        if not pend:
            return
        batch = dict(pend)
        pend.clear()
        t0 = time.monotonic()
        while True:
            try:
                flush(batch)
                if not K.pending_tx:
                    return
            except RuntimeError as exc:
                print(f'gửi vị trí lỗi: {exc}', flush=True)
            batch.update(K.pending_tx)
            K.pending_tx.clear()
            if time.monotonic() - t0 > 90:
                raise SystemExit('Gazebo không nhận vị trí trong 90 s')
            time.sleep(.5)

    def move(p, t):
        p, q = P.pose_of(p, t)
        req = Pose_V()
        m = req.pose.add()
        m.name = 'filmcam'
        m.position.x, m.position.y, m.position.z = p
        m.orientation.w, m.orientation.x, m.orientation.y, m.orientation.z = q
        for _ in range(20):
            ok, reply = node.request('/world/warehouse/set_pose_vector', req, Pose_V, Boolean, 3000)
            if ok and reply.data:
                return
            time.sleep(.2)
        raise SystemExit('Không dời được camera')

    def open_grabber(frames):
        frames.mkdir(parents=True, exist_ok=True)
        for f in frames.glob('*.jpg'):
            f.unlink()
        grabber[0] = subprocess.Popen([sys.executable, '-u', str(HERE / 'quay_chup.py'), str(frames)],
                                      stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)

    def close_grabber():
        grabber[0].stdin.close()
        grabber[0].wait(timeout=30)

    def grab(name, wait=2):
        grabber[0].stdin.write(f'{name} {wait}' + chr(10))
        grabber[0].stdin.flush()
        if not grabber[0].stdout.readline():
            raise SystemExit('Tiến trình chụp ảnh đã dừng')

    def shoot(p, t, name=None, wait=2):
        sync()
        move(p, t)
        name = name or f'f{len(meta):05d}.jpg'
        grab(name, wait)
        meta.append({'file': name, 't': round(K.scheduler.time, 2)})
        if len(meta) % 125 == 0:
            print(f'{len(meta)} khung, mô phỏng {K.scheduler.time:.0f} s, {time.monotonic() - began:.0f} s thực', flush=True)

    def follow_view(agv):
        """Chase view of a finished AGV: behind / above on a floor, from the side while it rides the lift."""
        x, y, z, yaw = K.poses[agv][:4]
        levels = list(K.LG.LEVELS)
        on_floor = min(abs(z - lv) for lv in levels) < .05
        if on_floor:
            back = shot.get('lui', 6.5)
            return ((x - back * math.cos(yaw) + 1.5, y - back * math.sin(yaw) - 1.5, z + shot.get('cao', 3.8)), (x, y, z + .6))
        side = shot['canh_thang']                    # (dx, dy) outward from the lift, camera level with the cabin
        return ((x + side[0], y + side[1], z + 2.2), (x, y, z + .9))

    def script():
        for khu in khus:
            yield from film(khu)
        print(f'XONG tất cả sau {time.monotonic() - began:.0f} s', flush=True)
        os._exit(0)

    def film(khu):
        shot.clear()
        shot.update(KHU[khu])
        meta.clear()
        folder = out / khu
        open_grabber(folder / ('thu' if test else 'khung'))
        start = float(shot['bat_dau'])
        if K.scheduler.time > start:
            print(f'{khu}: đã qua thời điểm bắt đầu {start:.0f} s (bỏ qua)', flush=True)
            close_grabber()
            return
        clock.fast = True
        while K.scheduler.time < start:
            yield
        clock.fast = False
        sync()
        grab('-', 2)
        print(f'bắt đầu quay {khu}: mô phỏng {K.scheduler.time:.0f} s, sau {time.monotonic() - began:.0f} s thực', flush=True)
        n = int(shot['giay'] * FPS)
        if 'theo' not in shot:
            p0, t0, p1, t1 = shot['p0'], shot['t0'], shot['p1'], shot['t1']
            if test:
                for i, q in enumerate((0., .5, 1.)):
                    shoot(P.lerp(p0, p1, q), P.lerp(t0, t1, q), f'thu_{i}.jpg', 4)
            else:
                move(p0, t0)
                grab('-', 3)
                step = int(shot.get('buoc', 1))          # 1 picture every `step` frames: faster playback
                for k in range(n):
                    q = ease(k / max(1, n - 1))
                    shoot(P.lerp(p0, p1, q), P.lerp(t0, t1, q))
                    for _ in range(step):
                        yield
        else:
            # follow the first finished AGV that picks up a trolley after the start, until it has dropped it
            seen = len(K.events)
            agv = None
            clock.fast = True
            while agv is None:
                for e in K.events[seen:]:
                    if e.get('state') == shot.get('su_kien', 'FINISHED_AGV_DISPATCHED') and (not shot.get('tang') or e.get('floor') == shot['tang']):
                        agv = f"finished_agv_{e.get('agv', e['lift'] - 1)}"
                        break
                seen = len(K.events)
                yield
            print(f'bám {agv} từ mô phỏng {K.scheduler.time:.0f} s', flush=True)
            clock.fast = False
            cam, aim = follow_view(agv)
            cam, aim = list(cam), list(aim)
            dropped_at, k = None, 0
            while k < int(shot.get('toi_da_giay', 120) * FPS):
                goal_cam, goal_aim = follow_view(agv)
                a = .06 if min(abs(K.poses[agv][2] - lv) for lv in K.LG.LEVELS) < .05 else .25
                cam = [c + (g - c) * a for c, g in zip(cam, goal_cam)]
                aim = [c + (g - c) * .2 for c, g in zip(aim, goal_aim)]
                if test and k % int(8 * FPS) == 0:
                    shoot(tuple(cam), tuple(aim), f'thu_{k // FPS:03d}.jpg', 4)
                elif not test:
                    shoot(tuple(cam), tuple(aim))
                for e in K.events[seen:]:
                    if e.get('state') == 'FINISHED_AGV_DROPPED' and f"finished_agv_{e.get('agv', e['lift'] - 1)}" == agv and dropped_at is None:
                        dropped_at = k
                seen = len(K.events)
                if dropped_at is not None and k - dropped_at > 3 * FPS:
                    break
                k += 1
                for _ in range(int(shot.get('buoc', 1))):
                    yield
        close_grabber()
        if not test:
            (folder / 'khung.json').write_text(json.dumps({'fps': FPS, 'khu': khu, 'khung': meta}, ensure_ascii=False), encoding='utf-8')
        print(f'xong {khu}: {len(meta)} khung, mô phỏng {K.scheduler.time:.0f} s, sau {time.monotonic() - began:.0f} s thực', flush=True)

    gen = script()

    def wrapped(batch):
        if not K.in_engine_loop:
            return flush(batch)
        pend.update(batch)
        if not clock.fast or time.monotonic() - sent[0] > 1.:      # fast-forward: refresh Gazebo once a second
            sync()
        try:
            next(gen)
        except StopIteration:
            pass
        except SystemExit as exc:
            print(f'Error: {exc}', flush=True)
            os._exit(1)
        except Exception:
            import traceback
            traceback.print_exc()
            os._exit(1)
    return wrapped


def run(khu, out, test):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    load_khu()
    import run_tong_hop as R
    read = R.read_json

    def read_json(path):
        d = read(path)
        if Path(path).name == 'tong_hop_config.json':
            d = dict(d)
            d.update(view_speed_multiplier=TUA, view_days=1)
        return d
    R.read_json = read_json
    load = R.load_controller

    def load_controller(*a, **k):
        K = load(*a, **k)
        K._flush_tx = install(K, khu.split(','), out, K._flush_tx, test)
        return K
    R.load_controller = load_controller
    import bang_thong_so
    import bang_nang_suat
    bang_thong_so.install = bang_nang_suat.install
    sys.argv = ['run_tong_hop.py', '--view', '--days', '1', '--out', str(out / 'bao_cao_do_dang')]
    R.main()
    os._exit(0)


def ghep(src, target):
    """Frames -> mp4 (H.264, 25 fps) like dock1.mp4."""
    src, target = Path(src), Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(['ffmpeg', '-y', '-loglevel', 'error', '-framerate', str(FPS), '-i', str(src / 'khung' / 'f%05d.jpg'),
                    '-c:v', 'libx264', '-preset', 'medium', '-crf', '19', '-pix_fmt', 'yuv420p', '-movflags', '+faststart',
                    str(target)], check=True)


if __name__ == '__main__':
    if sys.argv[1] == 'build':
        build()
    elif sys.argv[1] == 'ghep':
        ghep(sys.argv[2], sys.argv[3])
    else:
        run(sys.argv[2], sys.argv[3], '--thu' in sys.argv)
