"""Area name signs of the 3D scene of the mô phỏng tổng (build_tong_hop_world.py).

Each sign is a white board with the name in dark 3D letters on both faces (readable from the front and the back),
hung under the ceiling of each floor of the building, or above the equipment outside it. Letters are boxes made
from the text drawn with a TrueType font (Pillow), merged with the board into one static model "bien_ten_khu"
(sdf_parts.merge_boxes): Gazebo pays per model, not per triangle.

The letter rectangles of each text are cached in bien_ten_chu.json, so the scene can be built in WSL without Pillow
or Vietnamese fonts. Pillow is needed only for a text not yet in that file (python bien_ten.py rebuilds it).
"""
import json
import math
from pathlib import Path

HERE = Path(__file__).resolve().parent
CACHE = HERE / 'bien_ten_chu.json'
FONTS = ('C:/Windows/Fonts/arialbd.ttf', '/mnt/c/Windows/Fonts/arialbd.ttf',
         '/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf')
PX = 36                      # font size used to draw the text (pixels)

BOARD = '.96 .96 .92 1'      # board
FRAME = '.05 .30 .62 1'      # board edge
TEXT = '.04 .16 .42 1'       # letters

FLOOR_Z = (0., 4.5, 9., 13.5)   # four_floor_scene LEVELS (config.json output_levels)
SIGN_Z = 3.2                    # sign centre above the floor
CEILING_Z = 4.35                # underside of the slab above (FLOOR_H - .15): top of the hangers

# (text, x, y, height of a capital letter in m); the boards face south (-y), towards the default camera.
PER_FLOOR = [
    ('KHU SORTING HÀNG LẺ', -20.0, 3.6, .42),
    ('UNPACK BOX SAU SORTING', -21.5, 12.0, .42),
    ('KHU VỰC PICKING', -32.0, 26.0, .55),
    ('UNPACK BOX SAU XUẤT KHO', -9.0, 22.0, .42),
    ('VỊ TRÍ UNPACK PALLET + BUFFER', -5.9, 15.4, .22),   # south end of the buffer columns (four_floor_scene.UNPACK_X)
]
# (text, x, y, z centre, letter height): equipment outside the building and floor 1 docks
OUTSIDE = [
    ('KHU DOCKING - NHẬN HÀNG', -26.0, -12.5, 5.0, 1.0),
    ('KHO TỰ ĐỘNG 4-WAY SHUTTLE', 26.0, 2.0, 20.5, 1.4),
    ('BUFFER NHẬP KHO + THANG NÂNG NHẬP', 29.0, -1.0, 4.5, .55),
    ('THANG NÂNG XUẤT KHO', 1.5, 29.5, 20.0, .7),
]


def _font():
    from PIL import ImageFont
    for f in FONTS:
        if Path(f).exists():
            return ImageFont.truetype(f, PX)
    raise FileNotFoundError('Không tìm thấy font có dấu tiếng Việt: ' + ', '.join(FONTS))


def _rects(text):
    """Text -> letter rectangles (pixel units, y down) merged by rows, and the cap height in pixels."""
    from PIL import Image, ImageDraw
    font = _font()
    x0, y0, x1, y1 = font.getbbox(text)
    w, h = x1 - x0 + 2, y1 - y0 + 2
    img = Image.new('L', (w, h), 0)
    ImageDraw.Draw(img).text((1 - x0, 1 - y0), text, font=font, fill=255)
    px = img.load()
    cap = font.getbbox('H')
    rects, open_ = [], {}
    for y in range(h + 1):
        runs, x = [], 0
        while y < h and x < w:
            if px[x, y] > 127:
                s = x
                while x < w and px[x, y] > 127:
                    x += 1
                runs.append((s, x))
            else:
                x += 1
        now = {}
        for r in runs:
            now[r] = open_.pop(r, y)            # same run as the row above: extend it down
        rects += [[s, top, e, y] for (s, e), top in open_.items()]
        open_ = now
    return {'w': w, 'h': h, 'cap': cap[3] - cap[1], 'rects': rects}


def floor_text(f, text):
    return f'TẦNG {f} · {text}'


def texts():
    from manual_sorting import ZONES
    from finished_outbound import DOCKS
    return ([floor_text(f, t) for f in range(1, 5) for t, *_ in PER_FLOOR]
            + [t for t, *_ in OUTSIDE] + [name for name, _, _ in ZONES.values()]
            + ['ĐIỂM THẢ AGV'] + [f"DOCK {dock['id']:02d}" for dock in DOCKS])


def load_cache(build_missing=True):
    data = json.loads(CACHE.read_text(encoding='utf-8')) if CACHE.exists() else {}
    missing = [t for t in texts() if t not in data]
    if missing and build_missing:
        try:
            for t in missing:
                data[t] = _rects(t)
            CACHE.write_text(json.dumps(data, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')
        except (ImportError, FileNotFoundError) as exc:
            print(f'Biển tên: bỏ qua {len(missing)} biển chưa có chữ dựng sẵn ({exc}); chạy "python bien_ten.py" trên Windows', flush=True)
    return data


def _sign(text, x, y, z, cap_m, glyphs, k, hang_to=None):
    """Box visuals of one sign facing -y: board, edge, letters on the front and (mirrored to read right) the back."""
    from sdf_parts import box
    g = glyphs[text]
    s = cap_m / g['cap']                         # metres per pixel
    tw, th = g['w'] * s, g['h'] * s
    pad = cap_m * .6
    bw, bh, bd = tw + 2 * pad, th + 2 * pad * .7, .06
    out = [box(f'b{k}', x, y, z, bw, bd, bh, BOARD),
           box(f'e{k}t', x, y, z + bh / 2 + .03, bw + .12, bd + .02, .06, FRAME),
           box(f'e{k}b', x, y, z - bh / 2 - .03, bw + .12, bd + .02, .06, FRAME),
           box(f'e{k}l', x - bw / 2 - .03, y, z, .06, bd + .02, bh + .12, FRAME),
           box(f'e{k}r', x + bw / 2 + .03, y, z, .06, bd + .02, bh + .12, FRAME)]
    top = z + bh / 2 + .06
    if hang_to is not None and hang_to > top:                     # hangers up to the ceiling
        out += [box(f'h{k}{i}', x + d * (bw / 2 - .2), y, (top + hang_to) / 2, .03, .03, hang_to - top, FRAME)
                for i, d in enumerate((-1, 1))]
    depth = .025
    for i, (x0, y0, x1, y1) in enumerate(g['rects']):
        cx = ((x0 + x1) / 2 - g['w'] / 2) * s
        cz = (g['h'] / 2 - (y0 + y1) / 2) * s
        sx, sz = (x1 - x0) * s, (y1 - y0) * s
        out.append(box(f't{k}f{i}', x + cx, y - bd / 2 - depth / 2, z + cz, sx, depth, sz, TEXT))   # front (south)
        out.append(box(f't{k}b{i}', x - cx, y + bd / 2 + depth / 2, z + cz, sx, depth, sz, TEXT))   # back (north)
    return out


def model(floors=(1, 2, 3, 4)):
    """SDF of the static model holding every sign (floors: building floors whose signs are drawn)."""
    from sdf_parts import merge_boxes
    from cad_navigation import LAYOUT
    from manual_sorting import FLOOR_ZONES, ZONES
    glyphs = load_cache()
    vis, k = [], 0
    for f in floors:
        for text, x, y, cap in PER_FLOOR:
            text = floor_text(f, text)
            if text in glyphs:
                vis += _sign(text, x, y, FLOOR_Z[f - 1] + SIGN_Z, cap, glyphs, k, FLOOR_Z[f - 1] + CEILING_Z)
                k += 1
        for zone in FLOOR_ZONES.get(f, ()):
            text, (x0, y0, x1, _), _ = ZONES[zone]
            if text in glyphs:
                cap = min(.32, (x1-x0-1.)*glyphs[text]['cap']/glyphs[text]['w'])
                vis += _sign(text, (x0+x1)/2, y0+.7, FLOOR_Z[f-1]+1.45, cap, glyphs, k)
                k += 1
    for text, x, y, z, cap in OUTSIDE:
        if LAYOUT.cad52:
            if text.startswith('BUFFER'):
                x,y = LAYOUT.inbound_sign
            elif text.startswith('KHO'):
                x = LAYOUT.data['size'][0]/2
        if text in glyphs:
            vis += _sign(text, x, y, z, cap, glyphs, k)
            k += 1
    if not vis:
        return None
    return f'<model name="bien_ten_khu"><static>true</static><pose>0 0 0 0 0 0</pose><link name="body">{"".join(merge_boxes("bien_ten_khu", vis))}</link></model>'


if __name__ == '__main__':
    import sys
    sys.path.insert(0, str(HERE.parents[1]))
    if CACHE.exists() and '--giu' not in sys.argv:
        CACHE.unlink()
    d = load_cache()
    print(f'{CACHE.name}: {len(d)} biển, {sum(len(v["rects"]) for v in d.values())} khối chữ')
