"""Quay từng khung hình, chạy ngay trong bộ điều khiển: mô phỏng dừng lại chờ camera chụp xong mỗi khung.

Mỗi nhịp gửi vị trí của mô phỏng = 1 khung video (20 khung/giây), nên video luôn mượt dù máy dựng hình chậm.
Giữa các cảnh mô phỏng chạy nhanh (không nghỉ) tới khi tìm được AGV đang làm đúng công đoạn cần quay.
"""
import json
import math
import os
import subprocess
import sys
import time
from pathlib import Path

from gz.msgs10.boolean_pb2 import Boolean
from gz.msgs10.pose_v_pb2 import Pose_V
from gz.transport13 import Node

import quay_kich_ban as KB
import quay_phim as P

FPS = 20
OFFSET = (2.6, -5.0, 8.2)      # chase camera, steep so that signs and columns rarely hide the AGV


class _Clock:
    """time module of the controller: while 'fast' the frame pacing believes it is late, so it never sleeps."""

    def __init__(self):
        self.fast, self.shift = True, 0.

    def perf_counter(self):
        if self.fast:
            self.shift += 1.
        return time.perf_counter() + self.shift

    def __getattr__(self, name):
        return getattr(time, name)


def install(K, doan, out, flush, stats, carried):
    frames = out / 'khung'
    frames.mkdir(parents=True, exist_ok=True)
    for f in frames.glob('*.jpg'):
        f.unlink()
    node = Node()          # requests only: the images are received by the quay_chup.py process
    grabber = subprocess.Popen([sys.executable, '-u', str(Path(__file__).with_name('quay_chup.py')), str(frames)],
                               stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    clock = _Clock()
    K.time = clock
    pend, meta = {}, []
    sent = [0.]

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

    def move(p, t, mark=(0., 0., -60.)):
        p, q = P.pose_of(p, t)
        req = Pose_V()
        m = req.pose.add()
        m.name = 'filmcam'
        m.position.x, m.position.y, m.position.z = p
        m.orientation.w, m.orientation.x, m.orientation.y, m.orientation.z = q
        k = req.pose.add()
        k.name = 'moc'
        k.position.x, k.position.y, k.position.z = mark
        k.orientation.w = 1.
        for _ in range(20):
            ok, reply = node.request('/world/warehouse/set_pose_vector', req, Pose_V, Boolean, 3000)
            if ok and reply.data:
                return
            time.sleep(.2)
        raise SystemExit('Không dời được camera')

    def grab(name, wait=2):
        grabber.stdin.write(f'{name} {wait}' + chr(10))
        grabber.stdin.flush()
        if not grabber.stdout.readline():
            raise SystemExit('Tiến trình chụp ảnh đã dừng')

    def shoot(s, k, p, t, mark=(0., 0., -60.)):
        sync()
        move(p, t, mark)
        name = f'f{len(meta):05d}.jpg'
        grab(name)
        meta.append({'file': name, 'canh': s, 'giay': round(k / FPS, 3), 'so': stats()})
        if len(meta) % 100 == 0:
            print(f'{len(meta)} khung, mô phỏng {K.scheduler.time:.0f} s, {time.monotonic() - began[0]:.0f} s thực', flush=True)

    began = [time.monotonic()]

    def pick(process, a, b, used):
        kind, test = P.PROCESS[process]
        best = []
        for name, (k, x, y) in b.items():
            if name in used or name not in a or a[name][0] != k:
                continue
            if process == 'u1':
                if not name.startswith('u1_'):
                    continue
            elif k != kind or not name.startswith('p1_'):
                continue
            moved = math.dist((x, y), a[name][1:3])
            if moved < .8:
                continue
            d = P.to_station(x, y)
            dd = d - P.to_station(*a[name][1:3])
            if test is None or test(d, dd):
                best.append((d if process.endswith('_ra') else -d, moved, name))
        return max(best)[2] if best else None

    def snapshot():
        return {n: (k, x, y) for n, k, x, y, _ in carried(K)}

    def script():
        used = set()
        while K.scheduler.time < KB.BAT_DAU[doan]:
            yield
        sync()
        grab('-', 1)
        print(f'bắt đầu quay: mô phỏng {K.scheduler.time:.0f} s, sau {time.monotonic() - began[0]:.0f} s thực', flush=True)
        shots = KB.CANH[doan]
        for s, shot in enumerate(shots):
            secs = shot[0]
            if shot[2] != 'theo':
                p0, t0_, p1, t1 = shot[2:]
                clock.fast = False
                sync()
                move(p0, t0_)
                grab('-', 3)
                for k in range(int(secs * FPS)):
                    q = k / (secs * FPS)
                    q = q * q * (3 - 2 * q) * .6 + q * .4
                    shoot(s, k, P.lerp(p0, p1, q), P.lerp(t0_, t1, q))
                    yield
                print(f'xong cảnh {s + 1}/{len(shots)}', flush=True)
                continue
            process = shot[3]
            clock.fast = True
            start = last = K.scheduler.time
            a, name = snapshot(), None
            while name is None and K.scheduler.time - start < 2500:
                yield
                if K.scheduler.time - last >= 3.:
                    last = K.scheduler.time
                    b = snapshot()
                    name = pick(process, a, b, used)
                    a = b
            if name is None:
                print(f'cảnh {s + 1}: không tìm thấy AGV cho {process}', flush=True)
                continue
            used.add(name)
            print(f'cảnh {s + 1}: {process} -> {name}, mô phỏng {K.scheduler.time:.0f} s', flush=True)
            clock.fast = False
            aim = list(K.poses[name][:3])
            mark = list(aim)
            dropped, miss = None, 0
            for k in range(int(secs * FPS)):
                held = any(c[0] == name for c in carried(K))
                miss = 0 if held else miss + 1
                if False:       # the load detection is unreliable for trolleys: follow the AGV for the whole shot
                    if miss >= 30 and dropped is None:          # 1.5 s without the load: it has been set down
                        dropped = k - 30
                    if dropped is not None and k - dropped > 3.5 * FPS and k > 9 * FPS:
                        break
                if dropped is None:
                    goal = K.poses[name][:3]
                aim = [x + (y - x) * .09 for x, y in zip(aim, goal)]
                mark = [x + (y - x) * .35 for x, y in zip(mark, goal)]
                shoot(s, k, tuple(x + o for x, o in zip(aim, OFFSET)), (aim[0], aim[1], aim[2] + .8),
                      (mark[0], mark[1], mark[2] + 2.15))
                yield
            print(f'xong cảnh {s + 1}/{len(shots)} (đặt hàng ở khung {dropped})', flush=True)
        grabber.stdin.close()
        grabber.wait(timeout=30)
        (out / 'khung.json').write_text(json.dumps({'fps': FPS, 'khung': meta}, ensure_ascii=False), encoding='utf-8')
        print(f'XONG {len(meta)} khung sau {time.monotonic() - began[0]:.0f} s', flush=True)
        os._exit(0)

    gen = script()
    n = [0]

    def wrapped(batch):
        if not K.in_engine_loop:
            return flush(batch)
        pend.update(batch)
        n[0] += 1
        if not clock.fast or time.monotonic() - sent[0] > 1.:      # while searching: refresh Gazebo once a second
            sync()
        try:
            next(gen)
        except StopIteration:
            pass
        except Exception:
            import traceback
            traceback.print_exc()
            os._exit(1)
        except SystemExit as exc:
            print(f'Error: {exc}', flush=True)
            os._exit(1)

    return wrapped
