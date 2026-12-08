"""Biển logo ETEK trong cảnh 3D của mô phỏng tổng (logo_etek.png, thu nhỏ từ bộ logo công ty).

Gazebo (ogre) dựng ảnh bằng các khối hộp: mỗi dải điểm ảnh cùng loại thành 1 hộp, gộp thành 1 model tĩnh.
Tắt bằng "view_logo": false trong tong_hop_config.json.
"""
from pathlib import Path

HERE = Path(__file__).resolve().parent
IMAGE = HERE / 'logo_etek.png'
BLUE = '.047 .298 .635 1'
WHITE = '.98 .98 .98 1'


def _rects(px, w, h, inside):
    """Rectangles (x0, y0, x1, y1) covering the pixels where inside(pixel) is true."""
    rects, open_ = [], {}
    for y in range(h + 1):
        runs, x = [], 0
        while y < h and x < w:
            if inside(px[x, y]):
                s = x
                while x < w and inside(px[x, y]):
                    x += 1
                runs.append((s, x))
            else:
                x += 1
        now = {r: open_.pop(r, y) for r in runs}
        rects += [(s, top, e, y) for (s, e), top in open_.items()]
        open_ = now
    return rects


def model(floors):
    """SDF of the logo board (facing -y, at the north side of the picking area): above the one floor drawn, or
    larger above the top floor when all floors are drawn."""
    from PIL import Image
    import loose_goods as LG
    from sdf_parts import box, merge_boxes
    im = Image.open(IMAGE).convert('RGBA')
    w, h = im.size
    px = im.load()
    single = len(floors) == 1
    width = 6.5 if single else 14.
    s = width / w
    cx, cy, cz = (-22.3, 49.3, LG.LEVELS[floors[0] - 1] + 6.4) if single else (-19.2, 50., LG.LEVELS[-1] + 7.5)      # right of the picking total board
    out = []
    layers = (('blue', BLUE, 0., .06, lambda p: p[3] > 127),
              ('white', WHITE, -.04, .02, lambda p: p[3] > 127 and p[0] > 140 and p[1] > 160))
    for tag, color, dy, depth, inside in layers:
        for i, (x0, y0, x1, y1) in enumerate(_rects(px, w, h, inside)):
            out.append(box(f'logo_{tag}_{i}', cx + ((x0 + x1) / 2 - w / 2) * s, cy + dy,
                           cz - ((y0 + y1) / 2 - h / 2) * s, (x1 - x0) * s, depth, (y1 - y0) * s, color))
    name = f'logo_etek_{"".join(str(f) for f in floors)}'
    return (f'<model name="logo_etek"><static>true</static><pose>0 0 0 0 0 0</pose>'
            f'<link name="body">{"".join(merge_boxes(name, out))}</link></model>')
