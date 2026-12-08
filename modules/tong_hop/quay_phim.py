"""Quay phim cảnh đang chạy: đưa camera "filmcam" đi theo kịch bản, lưu khung hình + số liệu trực tiếp.

    python3 quay_phim.py <doan> <thu_muc> [--thu]      # --thu: chỉ chụp 1 ảnh cho mỗi cảnh (kiểm tra góc máy)
"""
import json
import math
import queue
import sys
import threading
import time
from pathlib import Path

from gz.msgs10.boolean_pb2 import Boolean
from gz.msgs10.image_pb2 import Image
from gz.msgs10.pose_v_pb2 import Pose_V
from gz.transport13 import Node

import quay_kich_ban as KB

FPS = 20


def pose_of(p, t):
    yaw = math.atan2(t[1] - p[1], t[0] - p[0])
    pitch = math.atan2(p[2] - t[2], math.hypot(t[0] - p[0], t[1] - p[1]))
    cy, sy, cp, sp = math.cos(yaw / 2), math.sin(yaw / 2), math.cos(pitch / 2), math.sin(pitch / 2)
    return p, (cy * cp, -sy * sp, cy * sp, sy * cp)          # (w, x, y, z)


class Camera:
    def __init__(self):
        self.n = Node()
        self.frame = None
        self.count = 0
        self.n.subscribe(Image, 'filmcam', self._on)

    def _on(self, m):
        self.frame = (m.width, m.height, m.data)
        self.count += 1

    def move(self, p, t, mark=(0., 0., -60.)):
        p, q = pose_of(p, t)
        req = Pose_V()
        m = req.pose.add()
        m.name = 'filmcam'
        m.position.x, m.position.y, m.position.z = p
        m.orientation.w, m.orientation.x, m.orientation.y, m.orientation.z = q
        k = req.pose.add()
        k.name = 'moc'
        k.position.x, k.position.y, k.position.z = mark
        k.orientation.w = 1.
        self.n.request('/world/warehouse/set_pose_vector', req, Pose_V, Boolean, 2000)


def lerp(a, b, q):
    return tuple(x + (y - x) * q for x, y in zip(a, b))


def stats(out):
    try:
        return json.loads((out / 'so_lieu.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}


STATIONS = [(x, 47.0) for x in (-40.2, -36.1, -32.1, -28.1, -24.1)] + [(-47.4, y) for y in (26.0, 30.0, 35.0, 39.0, 44.2)]


def to_station(x, y):
    return min(math.dist((x, y), s) for s in STATIONS)


def positions(out):
    try:
        return {a: (kind, x, y, z) for a, kind, x, y, z in json.loads((out / 'vitri.json').read_text(encoding='utf-8'))}
    except (OSError, ValueError):
        return {}


# process -> (kind carried, test(distance to the nearest picking station, its change over 1.5 s))
PROCESS = {
    'rack_ra': ('rack', lambda d, dd: d > 11 and dd < -.8),
    'rack_ve': ('rack', lambda d, dd: 1.2 < d < 8 and dd > .8),
    'trolley_ra': ('trolley', lambda d, dd: d > 11 and dd < -.8),
    'trolley_ve': ('trolley', lambda d, dd: 1.0 < d < 9 and dd > .8),
    'u1': ('u1_rack', None),
}


def find(out, process, wait_s=150):
    """Wait for an AGV that is doing the process; returns its name (None: nobody within wait_s)."""
    kind, test = PROCESS[process]
    kinds = (kind, 'u1_trolley') if process == 'u1' else (kind,)
    t0 = time.monotonic()
    while time.monotonic() - t0 < wait_s:
        a = positions(out)
        time.sleep(1.5)
        b = positions(out)
        best = []
        for name, (k, x, y, _) in b.items():
            if k not in kinds or name not in a or a[name][0] != k:
                continue
            moved = math.dist((x, y), a[name][1:3])
            if moved < .8:
                continue
            d, dd = to_station(x, y), to_station(x, y) - to_station(*a[name][1:3])
            if test is None or test(d, dd):
                best.append((d if process.endswith('_ra') else -d, moved, name))
        if best:
            return max(best)[2]
    return None


def follow(cam, out, name, secs, took):
    """Chase the AGV for secs seconds; took(now) is called every loop to record frames."""
    p = positions(out).get(name)
    aim = list(p[1:4])
    offset = (5.2, -8.4, 6.6)
    mark_at = list(aim)

    def place():
        cam.move(tuple(a + o for a, o in zip(aim, offset)), (aim[0], aim[1], aim[2] + .8), (mark_at[0], mark_at[1], mark_at[2] + 2.15))
    place()
    time.sleep(1.2)
    began = last = time.monotonic()
    while time.monotonic() - began < secs:
        now = time.monotonic()
        q = positions(out).get(name)
        if q:
            p = q
        k = 1 - math.exp(-(now - last) / .55)          # camera follows smoothly, the arrow closely
        k2 = 1 - math.exp(-(now - last) / .12)
        last = now
        aim = [a + (b - a) * k for a, b in zip(aim, p[1:4])]
        mark_at = [a + (b - a) * k2 for a, b in zip(mark_at, p[1:4])]
        place()
        took(now - began)
        time.sleep(.03)


def main():
    doan, out = sys.argv[1], Path(sys.argv[2])
    test = '--thu' in sys.argv
    frames = out / ('thu' if test else 'khung')
    frames.mkdir(parents=True, exist_ok=True)
    from PIL import Image as Pic
    cam = Camera()
    t0 = time.monotonic()
    while cam.count == 0:
        if time.monotonic() - t0 > 600:
            raise SystemExit('Camera không có hình sau 600 s')
        time.sleep(.5)
    print(f'camera có hình sau {time.monotonic() - t0:.0f} s', flush=True)
    start = KB.BAT_DAU[doan]
    while stats(out).get('t', 0) < start:
        if time.monotonic() - t0 > 2400:
            raise SystemExit(f'Mô phỏng chưa tới {start} s: {stats(out)}')
        time.sleep(2)
    a = cam.count
    time.sleep(5)
    print(f'mô phỏng {stats(out).get("t", 0):.0f} s, camera {(cam.count - a) / 5:.1f} hình/giây', flush=True)

    todo = queue.Queue()

    def writer():
        while True:
            item = todo.get()
            if item is None:
                return
            name, (w, h, data) = item
            Pic.frombytes('RGB', (w, h), data).save(frames / name, quality=92)

    th = threading.Thread(target=writer)
    th.start()
    meta = []
    shots = KB.CANH[doan]
    for s, shot in enumerate(shots):
        secs, caption = shot[:2]
        if shot[2] == 'theo':
            name = find(out, shot[3])
            print(f'cảnh {s + 1}: {shot[3]} -> {name}, mô phỏng {stats(out).get("t", 0):.0f} s', flush=True)
            if name is None:
                continue
            if test:
                follow(cam, out, name, 3, lambda now: None)
                todo.put((f'canh{s + 1}.jpg', cam.frame))
                continue
            st = {'k': 0, 'last': -1}

            def took(now, s=s, st=st):
                if int(now * FPS) >= st['k']:
                    st['k'] = int(now * FPS) + 1
                    n_ = f'f{len(meta):05d}.jpg'
                    todo.put((n_, cam.frame))
                    meta.append({'file': n_, 'canh': s, 'giay': round(now, 3), 'moi': cam.count != st['last'], 'so': stats(out)})
                    st['last'] = cam.count
            follow(cam, out, name, secs, took)
            fresh = sum(1 for m in meta if m['canh'] == s and m['moi'])
            print(f'cảnh {s + 1}/{len(shots)}: {fresh / secs:.1f} hình mới/giây', flush=True)
            continue
        p0, t0_, p1, t1 = shot[2:]
        cam.move(p0, t0_)
        time.sleep(3 if test else 1.2)                       # let the new view arrive before recording it
        if test:
            cam.move(lerp(p0, p1, .5), lerp(t0_, t1, .5))
            time.sleep(3)
            todo.put((f'canh{s + 1}.jpg', cam.frame))
            continue
        began, k, last = time.monotonic(), 0, -1
        while True:
            now = time.monotonic() - began
            if now >= secs:
                break
            q = now / secs
            q = q * q * (3 - 2 * q) * .6 + q * .4              # gentle ease in / out
            cam.move(lerp(p0, p1, q), lerp(t0_, t1, q))
            if int(now * FPS) >= k:
                k = int(now * FPS) + 1
                name = f'f{len(meta):05d}.jpg'
                todo.put((name, cam.frame))
                meta.append({'file': name, 'canh': s, 'giay': round(now, 3), 'moi': cam.count != last, 'so': stats(out)})
                last = cam.count
            time.sleep(.025)
        fresh = sum(1 for m in meta if m['canh'] == s and m['moi'])
        print(f'cảnh {s + 1}/{len(shots)}: {fresh / secs:.1f} hình mới/giây, mô phỏng {stats(out).get("t", 0):.0f} s', flush=True)
    todo.put(None)
    th.join()
    if not test:
        (out / 'khung.json').write_text(json.dumps({'fps': FPS, 'khung': meta}, ensure_ascii=False), encoding='utf-8')


if __name__ == '__main__':
    main()
