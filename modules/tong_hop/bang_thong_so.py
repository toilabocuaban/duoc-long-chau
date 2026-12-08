"""Equipment information boards of the 3D scene of the mô phỏng tổng: set-up values (count, maximum speed, ...)
in fixed 3D letters, and live values (vehicles moving now, their mean speed, pallets in / out this shift) on
mechanical number drums.

Gazebo Harmonic (ogre) draws no text that can change, and ignores run-time material changes and link poses
(tested: visual_config / material_color are accepted but not drawn). Only model poses update. So each live digit is
one model, a 10-sided drum with the digits 0..9 on its faces, behind a window in the board; run_tong_hop.py --view
rolls it (pose roll = digit x 36 deg) to show a digit. The rest of every board is one static model.

  build side  (build_tong_hop_world.py): models(floors, scene_names) -> SDF models; writes bang_thong_so.json
  view side   (run_tong_hop.py --view):   install(K) -> coroutine updating the drums from the simulation
"""
import json
import math
import re
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
CACHE = HERE / 'bang_thong_so_chu.json'
SPEC = HERE / 'bang_thong_so.json'
PX = 40

PLATE = '.16 .19 .23 1'      # board
FRAME = '.85 .55 .10 1'      # board edge
TEXT = '.95 .95 .92 1'       # fixed letters
TITLE = '.98 .78 .25 1'      # title letters
DRUM = '.05 .05 .06 1'       # drum faces / housing
DIGIT = '.35 1. .45 1'       # drum digits (LED green)

FLOOR_Z = (0., 4.5, 9., 13.5)
STEP = 2 * math.pi / 10      # one digit of a drum


# ---------------------------------------------------------------- glyphs (Pillow on build, cached)
def _glyph(text):
    """Letter rectangles of a text in font units: x from the pen origin, y down from the line top; advance; cap band."""
    import bien_ten
    from PIL import Image, ImageDraw, ImageFont
    font = ImageFont.truetype(next(f for f in bien_ten.FONTS if Path(f).exists()), PX)
    x0, y0, x1, y1 = font.getbbox(text)
    w, h = max(1, x1 - x0) + 2, max(1, y1 - y0) + 2
    img = Image.new('L', (w, h), 0)
    ImageDraw.Draw(img).text((1 - x0, 1 - y0), text, font=font, fill=255)
    px = img.load()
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
        now = {r: open_.pop(r, y) for r in runs}
        rects += [[s - 1 + x0, top - 1 + y0, e - 1 + x0, y - 1 + y0] for (s, e), top in open_.items()]
        open_ = now
    cap = font.getbbox('H')
    return {'adv': font.getlength(text), 'cap': [cap[1], cap[3]], 'rects': rects}


class Glyphs:
    def __init__(self):
        self.data = json.loads(CACHE.read_text(encoding='utf-8')) if CACHE.exists() else {}
        self.dirty = False

    def __getitem__(self, text):
        if text not in self.data:
            self.data[text] = _glyph(text)
            self.dirty = True
        return self.data[text]

    def save(self):
        if self.dirty:
            CACHE.write_text(json.dumps(self.data, ensure_ascii=False, separators=(',', ':')), encoding='utf-8')


def _text_boxes(box, g, x, zc, cap_m, color, y, depth, tag):
    """Box visuals of a text: pen at x, cap band centred on zc, letters on the plane y facing -y."""
    s = cap_m / (g['cap'][1] - g['cap'][0])
    mid = (g['cap'][0] + g['cap'][1]) / 2
    return [box(f'{tag}_{i}', x + (a + c) / 2 * s, y, zc - ((b + d) / 2 - mid) * s, (c - a) * s, depth, (d - b) * s, color)
            for i, (a, b, c, d) in enumerate(g['rects'])], g['adv'] * s


# ---------------------------------------------------------------- number drum
def drum_geometry(cap_m):
    f = cap_m * 1.6                              # face height
    w = cap_m * 1.05                             # face (digit) width
    a = f / (2 * math.tan(STEP / 2))             # apothem: axis -> face
    r = f / (2 * math.sin(STEP / 2))             # axis -> face edge
    return f, w, a, r


def drum_visuals(box, glyphs, cap_m, tag):
    """Drum in its own frame (axis x through the origin); face d shows digit d at the front (-y) when rolled d x 36 deg."""
    f, w, a, _ = drum_geometry(cap_m)
    out = []
    for d in range(10):
        th = d * STEP
        n = (0., -math.cos(th), math.sin(th))      # face normal (rolled by +th it becomes -y)
        u = (0., math.sin(th), math.cos(th))       # face up
        out.append(f'<visual name="{tag}f{d}"><pose>0 {n[1] * (a - .005):.4f} {n[2] * (a - .005):.4f} {-th:.5f} 0 0</pose>'
                   f'<geometry><box><size>{w:.4f} .01 {f:.4f}</size></box></geometry>'
                   f'<material><ambient>{DRUM}</ambient><diffuse>{DRUM}</diffuse></material></visual>')
        g = glyphs[str(d)]
        s = cap_m / (g['cap'][1] - g['cap'][0])
        mid = (g['cap'][0] + g['cap'][1]) / 2
        x0 = -g['adv'] * s / 2
        for i, (p, q, r_, t) in enumerate(g['rects']):
            gx = x0 + (p + r_) / 2 * s
            gv = -((q + t) / 2 - mid) * s
            c = (gx, n[1] * (a + .006) + u[1] * gv, n[2] * (a + .006) + u[2] * gv)
            out.append(f'<visual name="{tag}d{d}_{i}"><pose>{c[0]:.4f} {c[1]:.4f} {c[2]:.4f} {-th:.5f} 0 0</pose>'
                       f'<geometry><box><size>{(r_ - p) * s:.4f} .012 {(t - q) * s:.4f}</size></box></geometry>'
                       f'<material><ambient>{DIGIT}</ambient><diffuse>{DIGIT}</diffuse></material></visual>')
    return out


# ---------------------------------------------------------------- boards
def _cfg(path):
    return {k: v for k, v in json.loads(path.read_text(encoding='utf-8')).items() if not k.startswith('_')}


def _num(v):
    return f'{v:g}'.replace('.', ',')


VMAX = {}   # group regex -> maximum speed of the set-up (m/s)


def board_specs(floors, scene_names):
    """Boards: (id, x, y, z, letter height, [lines]); a line is a list of ('t', text) / ('d', live key, digits, decimals)."""
    kho = _cfg(HERE.parent / 'kho_tu_dong' / 'kho_config.json') if (HERE.parent / 'kho_tu_dong' / 'kho_config.json').exists() else {}
    vc = _cfg(HERE.parent / 'van_chuyen' / 'van_chuyen_config.json')
    so = _cfg(HERE.parent / 'sorting' / 'sorting_config.json')
    th = _cfg(HERE / 'tong_hop_config.json')

    def count(rx):
        return sum(1 for n in scene_names if re.fullmatch(rx, n))

    def vehicles(key, rx, label, vmax, extra=None):
        n = count(rx)
        lines = [[('t', f'{label} · {n} XE')], [('t', f'VẬN TỐC TỐI ĐA {_num(vmax)} M/S' + (f' · {extra}' if extra else ''))],
                 [('t', 'ĐANG CHẠY '), ('d', f'run:{rx}', len(str(n)), 0), ('t', f'/{n}   V TB '), ('d', f'v:{rx}', 2, 1), ('t', ' M/S')]]
        VMAX[rx] = float(vmax)
        return lines, n

    boards = []
    sh_rx, sh = r'shuttle_\d+', None
    lines, sh = vehicles('shuttle', sh_rx, 'SHUTTLE 4 CHIỀU', kho.get('shuttle_speed', 1.0),
                         f'GIA TỐC {_num(kho.get("shuttle_acceleration", .3))} M/S²')
    lines.append([('t', 'NHẬP TRONG CA '), ('d', 'in', 3, 0), ('t', '   XUẤT TRONG CA '), ('d', 'out', 3, 0)])
    from cad_navigation import LAYOUT
    store_x = LAYOUT.data['size'][0]/2 if LAYOUT.cad52 else 26.0
    in_x,in_y = LAYOUT.inbound_sign if LAYOUT.cad52 else (29.0, -1.0)
    boards.append(('kho', store_x, 2.0, 24.2, .34, lines))
    lines, _ = vehicles('in_lift', r'in_lift_\d+', 'THANG NÂNG NHẬP', kho.get('lift_speed', .8))
    boards.append(('thang_nhap', in_x, in_y, 7.4, .26, lines))
    lines, _ = vehicles('out_lift', r'out_lift_\d+', 'THANG NÂNG XUẤT', kho.get('lift_speed', .8))
    boards.append(('thang_xuat', 1.5, 29.5, 22.6, .26, lines))
    lines, _ = vehicles('agv', r'agv_\d+', 'AGV XE NÂNG NHẬP KHO', kho.get('agv_speed', .8))
    boards.append(('agv_nhap', 15.0, -6.5, 3.4, .16, lines))
    for f in floors:
        z = FLOOR_Z[f - 1] + 2.12
        lines, _ = vehicles(f'u1_{f}', rf'u1_agv_{f}_\d+', f'T{f} · AGV UNPACK BOX SAU SORTING', vc.get('u1_agv_speed', 1.0))
        boards.append((f'u1_{f}', -21.5, 12.0, z, .105, lines))
        lines, _ = vehicles(f'u2_{f}', rf'u2_agv_{f}_\d+', f'T{f} · AGV UNPACK BOX SAU XUẤT KHO', vc.get('u2_agv_speed', 1.0))
        boards.append((f'u2_{f}', -11.0, 22.0, z, .105, lines))
        lines, _ = vehicles(f'p1_{f}', rf'p1_agv_{f}_\d+', f'T{f} · AGV PICKING', vc.get('p1_agv_speed', 1.0))
        boards.append((f'p1_{f}', -32.0, 26.0, z, .105, lines))
        lines, _ = vehicles(f'xn_{f}', rf'z05_forklift_{f}', f'T{f} · XE NÂNG UNPACK', th.get('unpack_forklift_speed_mps', .8),
                            f'CHẠY {_num(th.get("unpack_forklift_duty_hours", 8))} H / SẠC {_num(th.get("unpack_forklift_charge_hours", 3))} H')
        boards.append((f'xn_{f}', -3.2, 27.0, FLOOR_Z[f - 1] + 2.35, .08, lines))
        boards.append((f'sort_{f}', -20.0, 3.6, z, .105, [
            [('t', f'T{f} · BĂNG TẢI SORTING')],
            [('t', f'BĂNG TẢI {_num(so.get("carton_conveyor_speed", .5))} M/S · BƯỚC THÙNG {_num(so.get("carton_belt_pitch_m", .97))} M')],
            [('t', f'DIVERTER {_num(so.get("diverter_speed_mps", .5))} M/S · NÂNG {_num(so.get("diverter_raise_s", 5))} S')]]))
    return boards


def models(floors, scene_names):
    """SDF of the boards (one static model) and of every live digit drum (one model each); writes the live spec."""
    from sdf_parts import box, merge_boxes
    glyphs = Glyphs()
    static, drums, live = [], [], []
    drum_mesh = {}
    plate_t = .03
    for bid, cx, cy, cz, cap, lines in board_specs(floors, scene_names):
        lh = cap * 2.1                                   # line height
        dgeo = drum_geometry(cap)
        # first pass: widths
        widths = []
        for li, line in enumerate(lines):
            c = cap * (1.25 if li == 0 else 1.)
            wsum = 0.
            for it in line:
                if it[0] == 't':
                    g = glyphs[it[1]]
                    wsum += g['adv'] * c / (g['cap'][1] - g['cap'][0])
                else:
                    wsum += it[2] * (dgeo[1] + cap * .12) + (cap * .35 if it[3] else 0)
            widths.append(wsum)
        bw = max(widths) + cap * 1.6
        bh = len(lines) * lh + cap * 1.2
        top = cz + bh / 2
        windows, vis, low, high = [], [], cz - bh / 2, cz + bh / 2
        for li, line in enumerate(lines):
            c = cap * (1.25 if li == 0 else 1.)
            zc = top - cap * .6 - lh * (li + .5)
            x = cx - bw / 2 + cap * .8
            for k, it in enumerate(line):
                if it[0] == 't':
                    bx, adv = _text_boxes(box, glyphs[it[1]], x, zc, c, TITLE if li == 0 else TEXT,
                                          cy - plate_t / 2 - .006, .012, f'{bid}_{li}_{k}')
                    vis += bx
                    x += adv
                    continue
                _, key, nd, dec = it
                f, w, a, r = dgeo
                names = []
                for j in range(nd):
                    if dec and j == nd - dec:            # decimal comma painted on the plate
                        gx, adv = _text_boxes(box, glyphs[','], x, zc, cap, TEXT, cy - plate_t / 2 - .006, .012, f'{bid}_{li}_{k}c')
                        vis += gx
                        x += cap * .35
                    xc = x + cap * .06 + w / 2
                    windows.append((xc - w / 2, zc - f * .47, xc + w / 2, zc + f * .47))
                    ax_y = cy + plate_t / 2 + a + .01
                    name = f'bang_so_{bid}_{li}_{k}_{j}'
                    if cap not in drum_mesh:
                        drum_mesh[cap] = merge_boxes(f'bang_trong_so_{len(drum_mesh)}', drum_visuals(box, glyphs, cap, 'dr'))
                    drums.append(f'<model name="{name}"><static>true</static><pose>{xc:.4f} {ax_y:.4f} {zc:.4f} 0 0 0</pose>'
                                 f'<link name="body">{"".join(drum_mesh[cap])}</link></model>')
                    # housing: open towards the window
                    hw, hd = w + cap * .12, 2 * r + .04
                    hy = ax_y
                    vis += [box(f'{name}_hb', xc, hy + r + .02, zc, hw, .02, hd, DRUM),
                            box(f'{name}_ht', xc, hy, zc + r + .02, hw, hd, .02, DRUM),
                            box(f'{name}_hd', xc, hy, zc - r - .02, hw, hd, .02, DRUM),
                            box(f'{name}_hl', xc - hw / 2, hy, zc, .02, hd, hd, DRUM),
                            box(f'{name}_hr', xc + hw / 2, hy, zc, .02, hd, hd, DRUM)]
                    names.append(name)
                    low, high = min(low, zc - r - .05), max(high, zc + r + .05)
                    x += w + cap * .12
                live.append({'key': key, 'decimals': dec, 'models': names,
                             'poses': [[float(re.search(r'<pose>([^<]*)</pose>', d).group(1).split()[i]) for i in range(3)]
                                       for d in drums[-nd:]]})
        # plate with the windows cut out (horizontal bands)
        # the plate also covers the drum housings behind it
        x0, x1, z0, z1 = cx - bw / 2, cx + bw / 2, low, high
        cz, bh = (z0 + z1) / 2, z1 - z0
        cuts = sorted({z0, z1, *[v for wdw in windows for v in (wdw[1], wdw[3])]})
        for zb, zt in zip(cuts, cuts[1:]):
            holes = sorted((wdw[0], wdw[2]) for wdw in windows if wdw[1] < (zb + zt) / 2 < wdw[3])
            xs = x0
            for hx0, hx1 in holes + [(x1, x1)]:
                if hx0 - xs > 1e-4:
                    vis.append(box(f'{bid}_p{len(vis)}', (xs + hx0) / 2, cy, (zb + zt) / 2, hx0 - xs, plate_t, zt - zb, PLATE))
                xs = max(xs, hx1)
        e = cap * .25
        vis += [box(f'{bid}_et', cx, cy, z1 + e / 2, bw + 2 * e, plate_t + .02, e, FRAME),
                box(f'{bid}_eb', cx, cy, z0 - e / 2, bw + 2 * e, plate_t + .02, e, FRAME),
                box(f'{bid}_el', x0 - e / 2, cy, cz, e, plate_t + .02, bh, FRAME),
                box(f'{bid}_er', x1 + e / 2, cy, cz, e, plate_t + .02, bh, FRAME)]
        static += vis
    glyphs.save()
    SPEC.write_text(json.dumps({'live': live, 'vmax': VMAX}, ensure_ascii=False, indent=1), encoding='utf-8')
    board = (f'<model name="bang_thong_so"><static>true</static><pose>0 0 0 0 0 0</pose>'
             f'<link name="body">{"".join(merge_boxes("bang_thong_so", static))}</link></model>')
    return [board] + drums


# ---------------------------------------------------------------- view side
def install(K, period_s=1.0, min_real_gap_s=.4):
    """Start the coroutine that rolls the drums (call inside the running event loop of a --view run); the caller
    cancels the returned task when the simulation ends."""
    if not SPEC.exists():
        return None
    spec = json.loads(SPEC.read_text(encoding='utf-8'))
    live, vmax = spec['live'], spec.get('vmax', {})
    if not live:
        return None
    groups = {}
    for it in live:
        kind, _, rx = it['key'].partition(':')
        if rx:
            groups.setdefault(rx, None)
    S = float(K.C.get('cycle_duration_s', 28800))
    import asyncio

    async def run():
        names, n_poses = {}, -1
        prev, t_prev = {}, K.scheduler.time
        ev_i, counts, shift = 0, {'in': 0, 'out': 0}, 0
        shown, last_real = {}, 0.
        while True:
            await K.engine.until(K.scheduler.time + period_s)
            t = K.scheduler.time
            if t - t_prev < period_s * .5:      # engine stopped (end of run): do not spin
                await asyncio.sleep(.2)
                continue
            dt = max(1e-6, t - t_prev)
            if len(K.poses) != n_poses:      # vehicles enter the pose table when they first move
                n_poses = len(K.poses)
                names = {rx: [n for n in K.poses if re.fullmatch(rx, n)] for rx in groups}
            vals = {}
            for rx, ns in names.items():
                moving, speeds = 0, []
                limit = 1.5 * vmax.get(rx, 2.)   # faster = placed (charger, home, lift ride), not driven
                for n in ns:
                    p = K.poses.get(n)
                    if p is None or p[2] < -4:
                        continue
                    q = prev.get(n)
                    prev[n] = tuple(p[:3])
                    if q is None:
                        continue
                    v = math.dist(p[:3], q) / dt
                    if .05 < v <= limit:
                        moving += 1
                        speeds.append(min(v, vmax.get(rx, v)))   # poses move in .25 s steps: clip sampling overshoot
                vals['run:' + rx] = moving
                vals['v:' + rx] = sum(speeds) / len(speeds) if speeds else 0.
            t_prev = t
            if int(t // S) != shift:
                shift, counts = int(t // S), {'in': 0, 'out': 0}
            evs = K.events
            for e in evs[ev_i:]:
                st = e.get('state')
                if st == 'PALLET_STORED':
                    counts['in'] += 1
                elif st == 'PALLET_EXIT_GATE':
                    counts['out'] += 1
            ev_i = len(evs)
            vals.update(counts)
            now = time.monotonic()
            if now - last_real < min_real_gap_s:
                continue
            last_real = now
            batch = {}
            for it in live:
                v = vals.get(it['key'], 0)
                nd = len(it['models'])
                n = min(int(round(v * 10 ** it['decimals'])), 10 ** nd - 1)
                digits = str(n).zfill(nd)
                for name, pose, ch in zip(it['models'], it['poses'], digits):
                    if shown.get(name) != ch:
                        shown[name] = ch
                        batch[name] = (pose[0], pose[1], pose[2], int(ch) * STEP, 0., 0.)
            if batch:
                K._flush_tx(batch)

    return asyncio.get_event_loop().create_task(run())
