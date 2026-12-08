"""Tiến trình chụp ảnh riêng cho quay_khoa.py: chỉ nghe camera "filmcam", nhận tên file qua stdin, lưu ảnh rồi trả lời.

Tách riêng vì trong cùng một tiến trình Python, nhận ảnh liên tục làm nghẽn các lệnh gửi vị trí sang Gazebo.
"""
import sys
import threading
import time
from pathlib import Path

from gz.msgs10.image_pb2 import Image
from gz.transport13 import Node
from PIL import Image as Pic

frames = Path(sys.argv[1])
state = {'n': 0, 'frame': None}
new = threading.Condition()


def on_image(m):
    with new:
        state['frame'] = (m.width, m.height, m.data)
        state['n'] += 1
        new.notify_all()


node = Node()
node.subscribe(Image, 'filmcam', on_image)

for line in sys.stdin:
    parts = line.split()
    if not parts:
        continue
    name, wait = parts[0], int(parts[1])
    with new:
        target = state['n'] + wait
        ok = new.wait_for(lambda: state['n'] >= target, timeout=600 if state['n'] == 0 else 10)
        frame = state['frame']
    if frame is not None and name != '-':
        w, h, data = frame
        Pic.frombytes('RGB', (w, h), data).save(frames / name, quality=92)
    print('ok' if ok else 'cham', flush=True)
