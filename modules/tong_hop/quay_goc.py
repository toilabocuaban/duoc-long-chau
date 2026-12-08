"""Chỉnh góc quay trong cửa sổ Gazebo đang chạy (File 31 hoặc 32) để tự quay màn hình.

Chạy trong lúc cảnh 3D đang chạy:  33-Goc-Quay.cmd
Gõ số rồi Enter:
  1  Khu sorting + unpack sau sorting (toàn cảnh)        2  Trạm unpack sau sorting (cận cảnh)
  3  AGV lấy RACK ra trạm picking     4  AGV lấy TROLLEY ra trạm picking
  5  AGV trả RACK về khu lưu trữ      6  AGV trả TROLLEY về khu tập kết      7  AGV ở khu unpack sau sorting
  0  Thôi bám theo AGV (trở lại tự do)   g  Đổi sang AGV khác cho công đoạn vừa chọn   q  Thoát
3-7: chương trình tự tìm một AGV đang làm đúng công đoạn rồi camera bám theo (mũi tên cam trên AGV không có,
camera nằm cao phía sau, nhìn xuống). Chuột vẫn xoay/zoom được khi đang bám.
"""
import math
import sys
import threading
import time

from gz.msgs10.boolean_pb2 import Boolean
from gz.msgs10.gui_camera_pb2 import GUICamera
from gz.msgs10.pose_pb2 import Pose
from gz.msgs10.pose_v_pb2 import Pose_V
from gz.msgs10.stringmsg_pb2 import StringMsg
from gz.msgs10.vector3d_pb2 import Vector3d
from gz.transport13 import Node

F4 = 13.5
STATIONS = [(x, 47.0) for x in (-40.2, -36.1, -32.1, -28.1, -24.1)] + [(-47.4, y) for y in (26.0, 30.0, 35.0, 39.0, 44.2)]
VIEWS = {'1': ((-37, -2, F4 + 9.5), (-24, 11, F4 + 1)), '2': ((-24, 3, F4 + 5.5), (-18, 12.5, F4 + 1))}
CARRIED = (('k04_stock_4_', 'rack'), ('k04_sku_4_', 'rack'), ('p1_trolley_4_', 'trolley'), ('k06_trolley_4_', 'trolley'),
           ('u1_rack_4_', 'u1'), ('u1_trolley_4_', 'u1'))
PROCESS = {
    '3': ('rack', lambda d, dd: d > 11 and dd < -.8), '4': ('trolley', lambda d, dd: d > 11 and dd < -.8),
    '5': ('rack', lambda d, dd: 1.2 < d < 8 and dd > .8), '6': ('trolley', lambda d, dd: 1 < d < 9 and dd > .8),
    '7': ('u1', None)}
OFFSET = (2.6, -5.0, 8.2)
TOPIC = '/world/warehouse/pose/info'

node = Node()
poses = {}          # name -> (x, y, z, time of last update)


def on_poses(msg):
    now = time.monotonic()
    for p in msg.pose:
        if '::' not in p.name and p.name.startswith(('p1_agv_4_', 'u1_agv_4_', 'k04_', 'p1_trolley_4_', 'k06_trolley_4_', 'u1_rack_4_', 'u1_trolley_4_')):
            old = poses.get(p.name)
            if old is None or abs(old[0] - p.position.x) + abs(old[1] - p.position.y) > 1e-3:
                poses[p.name] = (p.position.x, p.position.y, p.position.z, now)      # time of the last movement


def carrying():
    """{agv: (kind, x, y)} for floor-4 AGVs that are moving together with a rack / trolley."""
    now = time.monotonic()
    loads = [(n, k, p) for n, p in list(poses.items()) for pre, k in CARRIED if n.startswith(pre) and now - p[3] < 1.5]
    out = {}
    for name, p in list(poses.items()):
        if not name.startswith(('p1_agv_4_', 'u1_agv_4_')) or now - p[3] > 1.5:
            continue
        u1 = name.startswith('u1')
        for n, kind, q in loads:
            if abs(q[0] - p[0]) + abs(q[1] - p[1]) < .15 and abs(q[2] - p[2]) < 1. and (u1 or kind != 'u1'):
                out[name] = (kind, p[0], p[1])
                break
    return out


def to_station(x, y):
    return min(math.dist((x, y), s) for s in STATIONS)


def find(key, skip=()):
    # Listening to all poses floods this process, so requests to the camera would stall: listen only while searching.
    node.subscribe(Pose_V, TOPIC, on_poses)
    try:
        return _find(key, skip)
    finally:
        node.unsubscribe(TOPIC)
        poses.clear()


def _find(key, skip):
    kind, test = PROCESS[key]
    for _ in range(40):
        a = carrying()
        time.sleep(2.0)
        b = carrying()
        best = []
        for name, (k, x, y) in b.items():
            if k != kind or name in skip or name not in a or a[name][0] != k:
                continue
            if math.dist((x, y), a[name][1:]) < .8:
                continue
            d, dd = to_station(x, y), to_station(x, y) - to_station(*a[name][1:])
            if test is None or test(d, dd):
                best.append((d if key in '34' else -d, name))
        if best:
            return max(best)[1]
        print('  ... đang chờ AGV làm đúng công đoạn này', flush=True)
    return None


def request(service, req, rep=Boolean):
    for _ in range(4):          # the first request may fail while the service is still being discovered
        ok, reply = node.request(service, req, type(req), rep, 3000)
        if ok:
            return getattr(reply, 'data', True)
        time.sleep(1)
    return False


def unfollow():
    request('/gui/follow', StringMsg(data=''))


def goto(p, t):
    unfollow()
    yaw = math.atan2(t[1] - p[1], t[0] - p[0])
    pitch = math.atan2(p[2] - t[2], math.hypot(t[0] - p[0], t[1] - p[1]))
    cy, sy, cp, sp = math.cos(yaw / 2), math.sin(yaw / 2), math.cos(pitch / 2), math.sin(pitch / 2)
    m = GUICamera()
    m.name = 'gzclient_camera'
    m.pose.position.x, m.pose.position.y, m.pose.position.z = p
    m.pose.orientation.w, m.pose.orientation.x, m.pose.orientation.y, m.pose.orientation.z = cy * cp, -sy * sp, cy * sp, sy * cp
    for _ in range(4):
        if request('/gui/move_to/pose', m):
            return True
        time.sleep(1)
    return False


def follow(name):
    ok = request('/gui/follow', StringMsg(data=name))
    request('/gui/follow/offset', Vector3d(x=OFFSET[0], y=OFFSET[1], z=OFFSET[2]))
    return ok


def main():
    print(__doc__)
    time.sleep(2)
    last, skip = None, set()
    while True:
        try:
            c = input('> ').strip().lower()
        except EOFError:
            return
        if c == 'q':
            unfollow()
            return
        if c == '0':
            unfollow()
        elif c in VIEWS:
            print('đã chuyển góc' if goto(*VIEWS[c]) else 'không điều khiển được camera (cảnh 3D đang chạy chưa?)')
        elif c in PROCESS or (c == 'g' and last):
            key = last if c == 'g' else c
            if c == 'g':
                skip.add(name)
            else:
                skip = set()
            last = key
            name = find(key, skip)
            if name is None:
                print('chưa thấy AGV nào đang làm công đoạn này, thử lại sau ít phút')
                continue
            print(f'  bám theo {name}' if follow(name) else '  không bám theo được')


if __name__ == '__main__':
    main()
