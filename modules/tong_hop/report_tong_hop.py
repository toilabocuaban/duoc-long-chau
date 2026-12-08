"""Excel report of the mô phỏng tổng: every module measured inside the one integrated run, compared with its standalone
result, plus the measured hand-overs between modules."""
import json
import re
import sys
from datetime import datetime
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.chart import BarChart, Reference

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from report_common import save_workbook, BAD, INFO, OK, Sheet, hms  # noqa: E402
import ten_khu as TK  # noqa: E402

SHORT = 'THIẾU ĐẦU VÀO'


def normalize(r):
    """Displayed names (ten_khu.py) for results written with the old area codes, and the workers of Zone 05 + U2
    merged into one area. Idempotent."""
    for row in r['cong_doan']:
        if not row.get('chay_rieng_khoa'):
            row['chay_rieng_khoa'] = list(STAGE_KEY.get(row['chi_tieu'], (None, None)))
        row['chi_tieu'] = TK.doi_ten(row['chi_tieu'])
    res = [x for x in r['nguon_luc'] if not x.get('gop')]
    for x in res:
        x['ten'] = TK.doi_ten(x['ten'])
    vc = (r.get('tham_so') or {}).get('module', {}).get('van_chuyen', {}) or {}
    for name, key in ((TK.CN_U1, 'u1_workers_per_station'), (TK.CN_U2_LO, 'u2_workers_per_station'), (TK.CN_P1, 'p1_workers_per_station')):
        x = next((x for x in res if x['ten'] == name), None)
        if x and not x.get('so_tram'):
            x['so_tram'] = x['so_luong']
            x['so_luong'] = x['so_tram'] * max(1, int(vc.get(key) or 1))     # a station of N workers is one record
    z05 = next((x for x in res if x['ten'] == TK.CN_Z05), None)
    u2 = next((x for x in res if x['ten'] == TK.CN_U2_LO), None)
    if z05 and u2:
        total = z05['so_luong'] + u2['so_luong']
        merged = {'module': z05['module'], 'ten': TK.CN_U2, 'so_luong': total, 'gop': True,
                  **{k: (z05[k] * z05['so_luong'] + u2[k] * u2['so_luong']) / total for k in ('lam_viec', 'cho', 'ranh')}}
        res.insert(res.index(z05), merged)
    r['nguon_luc'] = res
    for rm in (r.get('module_bao_cao') or {}).values():
        if isinstance(rm, dict) and not rm.get('_loi_dung'):
            rm['tich_hop'] = True       # module criteria may judge against what the real upstream delivered


def stage(r, key):
    """Row of cong_doan by its standalone key, e.g. ('van_chuyen', 'z05_keo')."""
    return next((x for x in r['cong_doan'] if tuple(x.get('chay_rieng_khoa') or ()) == key), None)


def busiest(r, k=3):
    """Busiest resources; the merged area row is left out (its two tasks are listed)."""
    return sorted((x for x in r['nguon_luc'] if not x.get('gop')), key=lambda x: -x['lam_viec'])[:k]


def trend_ok(values, plan_shift=None):
    """Backlog at shift end must not keep growing. Least-squares trend over the steady days (day 1 skipped): the
    growth it implies over the period must stay within max(5, 5 % of one shift's plan) - day-to-day swings of a
    queue (e.g. 0 to 20 cartons at U1) are not a trend. Returns (ok, growth over the period, tolerance)."""
    steady = values[1:] if len(values) > 2 else values
    n = len(steady)
    if n < 2:
        return True, 0.0, 5.0
    xm, ym = (n - 1) / 2, sum(steady) / n
    slope = sum((x - xm) * (y - ym) for x, y in enumerate(steady)) / sum((x - xm) ** 2 for x in range(n))
    growth = slope * (n - 1)
    tol = max(5.0, 0.05 * float(plan_shift or 0))
    return growth <= tol, growth, tol


def verdict(row, ratio):
    plan, out, backlog = row['ke_hoach'], row['dau_ra'], row['ton_cuoi_ca']
    keeps_up = True
    if backlog and backlog[0] is not None:
        keeps_up, _, _ = trend_ok(backlog, row.get('ke_hoach_ca'))
    if not plan:
        return (OK if keeps_up else BAD), keeps_up
    if out >= ratio * plan and keeps_up:
        return OK, keeps_up
    if keeps_up and row['dau_vao'] is not None and row['dau_vao'] < ratio * plan:
        return SHORT, keeps_up      # this stage keeps up; its input from the previous stage is short
    return BAD, keeps_up


STANDALONE = {'docking': 'ket_qua_docking.json', 'kho_tu_dong': 'ket_qua_kho.json', 'sorting': 'ket_qua_sorting.json',
              'van_chuyen': 'ket_qua_van_chuyen.json'}
# standalone key of each stage, for results written before rows carried 'chay_rieng_khoa'
STAGE_KEY = {'Xe tải được giải phóng': ('docking', 'xe'), 'Pallet tới buffer nhập kho': ('docking', 'pallet_kho'),
             'Pallet lẻ tới vị trí cấp băng sorting': ('docking', 'pallet_sorting'), 'Nhập kho: pallet cất vào kệ': ('kho_tu_dong', 'nhap_cat'),
             'Xuất kho: pallet ra cổng tầng': ('kho_tu_dong', 'xuat_ra_cong'), 'Hoàn kho: pallet cất lại kệ': ('kho_tu_dong', 'hoan_cat'),
             'Pallet lẻ bốc hết lên băng': ('sorting', 'pallet_het'), 'Thùng lẻ tới đầu nhánh 4 tầng': ('sorting', 'thung_den_tang'),
             'U1: thùng bóc vào tote': ('van_chuyen', 'u1_boc'), 'Zone 05: pallet kéo khỏi cổng': ('van_chuyen', 'z05_keo'),
             'U2: thùng bóc vào tote': ('van_chuyen', 'u2_boc'), 'P1: thùng đóng gói': ('van_chuyen', 'p1_dong_goi')}


def add_standalone(r):
    """'Chạy riêng' column: the latest standalone result of each module (reports/<module>/ket_qua_*.json), scaled to
    the same number of shifts. Read when the report is written, so re-running a module and --report-only refreshes it."""
    if r.get('co_so_gp'):
        for row in r['cong_doan']:
            row['chay_rieng'] = None
        return  # User requested evaluation of the integrated run only.
    reports = Path(__file__).resolve().parents[2] / 'reports'
    cache = {}
    for row in r['cong_doan']:
        mod, key = row.get('chay_rieng_khoa') or (None, None)
        if mod not in cache:
            f = reports / mod / STANDALONE[mod] if mod in STANDALONE else None
            cache[mod] = __import__('json').loads(f.read_text(encoding='utf-8')) if f and f.exists() else None
        res = cache[mod]
        if res:
            days = res.get('so_ngay') or res.get('thong_so', {}).get('days')
            val = res.get('tong', {}).get(key)
            row['chay_rieng'] = val / days * r['so_ngay'] if (val is not None and days) else None
        else:
            row['chay_rieng'] = None


def export(r, out_dir):
    out_dir = Path(out_dir)
    ratio = float(r.get('nguong', 0.98))
    normalize(r)
    add_standalone(r)
    # U2 plan in cartons: a partial pallet that went back to the rack holds only its leftover cartons when it is
    # dispatched again, which happens only when the modules run together. Count the plan with the cartons really on
    # the pallets Zone 05 pulled, scaled to the planned number of pallets.
    z05 = stage(r, ('van_chuyen', 'z05_keo'))
    u2 = stage(r, ('van_chuyen', 'u2_boc'))
    if z05 and u2 and z05['dau_ra'] and u2['dau_vao'] and not u2.get('ke_hoach_goc'):
        u2['ke_hoach_goc'] = u2['ke_hoach']
        u2['ke_hoach'] = u2['dau_vao'] * z05['ke_hoach'] / z05['dau_ra']
        u2['ke_hoach_ca'] = u2['ke_hoach'] / r['so_ngay']
    # results written by an earlier runner listed the dock doors twice
    r['nguon_luc'] = [x for x in r['nguon_luc'] if x['ten'] != 'Công nhân dock (theo vị trí)']
    for x in r['nguon_luc']:
        if x['ten'] == 'Cửa dock':
            x['ten'] = 'Cửa dock (có xe đang xử lý)'
    wb = Workbook()
    # Report agreed with the user (2026-12-02): only Tong_Quan + the three area sheets (B_Inbound, C_Luu_Tru, D_Picking).
    _summary(wb.active, r, ratio)
    _scrub_codes(wb)
    path = out_dir / f"Bao_Cao_Tong_Hop_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
    save_workbook(wb, path)
    try:
        save_workbook(wb, out_dir / 'Bao_Cao_Tong_Hop_Moi_Nhat.xlsx')
    except PermissionError:
        print('Cảnh báo: Bao_Cao_Tong_Hop_Moi_Nhat.xlsx đang mở trong Excel nên chưa cập nhật; xem file có dấu thời gian.', flush=True)
    return path


# Overview sheet of every module report (report_<module>._overview), drawn from the module result measured inside the
# integrated run (module_views.py): same layout, same criteria, same code as when the module runs on its own.
MODULE_SHEETS = [('M2_Kho_Tu_Dong', 'kho', 'Module 2 — Kho tự động'),
                 ('M3_Sorting', 'sorting', 'Module 3 — Sorting'), ('M4_Van_Chuyen', 'van_chuyen', 'Module 4 — Vận chuyển khu 4 tầng')]
INTEGRATED = ('Mô phỏng tổng: module trước và sau chạy thật trong cùng mô hình, đầu vào của module là đầu ra đo được của '
              'module trước (không dùng giả định bàn giao). Thời gian bàn giao đo thực: sheet Chi_Tieu, mục IV.')


# Area codes of the code / config keys never appear in the report: u1_ / u2_ / z05_ / p1_ key prefixes are shown with
# the displayed short codes (BSS = unpack box sau sorting, BXK-LO / BXK-KEO = unpack box sau xuất kho, PDG = khu vực
# picking, as the worker ids of ten_khu.MA_GHI_CHU), and the words U1 / U2 / P1 / Zone 05 with the area names.
_KEY_PREFIX = [(re.compile(r'(?i)\bu1_'), 'bss_'), (re.compile(r'(?i)\bu2_'), 'bxk_lo_'), (re.compile(r'(?i)\bz05_'), 'bxk_keo_'),
               (re.compile(r'(?i)\bp1_'), 'pdg_')]


def _scrub_codes(wb):
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for c in row:
                v = c.value
                if isinstance(v, str) and not v.startswith('='):
                    for rx, new in _KEY_PREFIX:
                        v = rx.sub(new, v)
                    v = TK.doi_chu(v)
                    if v != c.value:
                        c.value = v


def _module_sheet(ws, key, rm, r):
    import importlib
    name = ws.title
    if not rm or rm.get('_loi_dung'):
        s = Sheet(ws, [100])
        s.title(f'{name}: chưa có số liệu', 'Kết quả này được ghi bởi bản chạy cũ hoặc lỗi khi dựng số liệu module: '
                + (rm or {}).get('_loi_dung', 'chạy lại run_tong_hop.py'))
        return
    folder = {'docking': 'docking', 'kho': 'kho_tu_dong', 'sorting': 'sorting', 'van_chuyen': 'van_chuyen'}[key]
    path = str(Path(__file__).resolve().parents[1] / folder)
    if path not in sys.path:
        sys.path.insert(0, path)
    rep = importlib.import_module(f'report_{key}')
    if key == 'sorting':
        rep._overview(ws, rm, None)
    else:
        rep._overview(ws, rm)
    ws.title = name
    # Same sheet as the module report; mark it as measured in the integrated run and replace the hand-over assumptions.
    ws['A1'] = f'{ws["A1"].value} — ĐO TRONG MÔ PHỎNG TỔNG'
    for row in ws.iter_rows():
        a = row[0].value
        if a == 'Khâu sau' and len(row) >= 5:
            row[2].value = 'chạy thật'
            row[4].value = 'Mô phỏng tổng: khâu sau chạy thật, không dùng giá trị giả định này'
        for cell in row:
            if isinstance(cell.value, str) and cell.value.startswith('Kết quả giả định'):
                cell.value = INTEGRATED


def _module_counts(key, rm):
    """(criteria ĐẠT, KHÔNG ĐẠT, tham khảo) of the module report's evaluate() on the integrated result."""
    import importlib
    if not rm or rm.get('_loi_dung'):
        return None
    folder = {'docking': 'docking', 'kho': 'kho_tu_dong', 'sorting': 'sorting', 'van_chuyen': 'van_chuyen'}[key]
    path = str(Path(__file__).resolve().parents[1] / folder)
    if path not in sys.path:
        sys.path.insert(0, path)
    ev = importlib.import_module(f'report_{key}').evaluate(rm)
    rows = ev[0] if isinstance(ev, tuple) else ev
    bad = sum(1 for e in rows if e['ket_qua'] == BAD)
    good = sum(1 for e in rows if e['ket_qua'] == OK)
    return good, bad, len(rows) - good - bad


def _fmt_t(minutes):
    """Duration in minutes -> '6 phút 25 giây' / '1 giờ 05 phút' / '40 giây'."""
    s = int(round((minutes or 0) * 60))
    if s < 60:
        return f'{s} giây'
    if s < 3600:
        return f'{s // 60} phút {s % 60:02d} giây'
    return f'{s // 3600} giờ {s % 3600 // 60:02d} phút'


def _worst(verdicts):
    return BAD if BAD in verdicts else SHORT if SHORT in verdicts else OK


# Utilisation notes on sheet Tong_Quan: below LOW the resource is under-used, at or above HIGH it is near its limit.
UTIL_LOW, UTIL_HIGH = 0.35, 0.85
# Sizes of the 3D models (loose_goods.CARTON; one medicine box of the 2 x 2 cluster in four_floor_scene) in mm.
MODEL_CARTON_MM, MODEL_BOX_MM = '400×300×250', '70×147×200'
BELT_HEIGHT_M = 0.6     # carton belt height above the floor (proposal slide 25: H = +0.6 m)
# Rows of the 'THÔNG TIN CHUNG' group left visible when the sheet opens (scope + key requirements), per area.
GROUP_KEEP_INPUT = {'B': 3, 'C': 5, 'D': 5}
DETAIL_SHEETS = ('B_Inbound', 'C_Luu_Tru', 'D_Picking')


def _summary(ws, r, ratio):
    """Sheet 1 'Tong_Quan' in the form agreed with the customer team (Bao_Cao_Tong_Hop_chi_tiet_gui_Claude.xlsx):
    columns Khu vực | Nội dung (group) | Hạng mục | Yêu cầu KH | Giải pháp | Mô phỏng: Thông số, Hiệu suất | Đơn vị |
    Đáp ứng / ghi chú; one group per equipment / station / floor, as in parts B, C, D of the proposal."""
    from report_common import LINE_PT, text_lines
    ws.title = 'Tong_Quan'
    n, S = r['so_ngay'], r['ca_s']
    period = n * S
    mods = (r.get('tham_so') or {}).get('module') or {}
    kh, so, vc = (mods.get(k) or {} for k in ('kho', 'sorting', 'van_chuyen'))
    sim_carton = '×'.join(str(int(v)) for v in so['carton_dims_mm']) if so.get('carton_dims_mm') else MODEL_CARTON_MM
    mb = r.get('module_bao_cao') or {}
    rk, rv = mb.get('kho') or {}, mb.get('van_chuyen') or {}
    tb_k, tb_v = rk.get('thiet_bi') or {}, rv.get('thiet_bi') or {}
    tg_k = rk.get('tong') or {}
    ck = rk.get('chu_ky_phut') or {}
    spec = r.get('model_specs') or {}
    base = r.get('base_config_snapshot') or {}
    carton = base.get('carton_specs') or {}
    belts = r.get('conveyor_usage') or {}
    fork = r.get('unpack_forklift') or {}
    plan, b, tk = r['ke_hoach'], r['ban_giao'], r['ton_kho']
    floors = list(range(1, int(tb_v.get('tang', 4)) + 1))
    per_floor = {x['tang']: x for x in rv.get('theo_tang') or []}
    routes = {x['ma']: x for x in rv.get('lo_tuyen') or []}
    levels = base.get('output_levels') or [0, 4.5, 9, 13.5]
    mean = lambda v: sum(v) / len(v) if v else None  # noqa: E731
    dims = lambda v: '×'.join(f'{x:g}' for x in v) if v else None  # noqa: E731

    def st(mod, key):
        return stage(r, (mod, key)) or {}

    def per_shift(mod, key):
        x = st(mod, key)
        return x['dau_ra'] / n if x else None

    def group_util(kind, floor):
        rows = [x for x in (rv.get('cong_nhan') or {}).get(kind, []) if x['tang'] == floor]
        return len(rows), (mean([x['lam_viec'] for x in rows]) or 0) / 100

    def agv_util(kind, floor):
        # Hiệu suất AGV = chạy + chờ (traffic / trong nhiệm vụ) + chờ pick tại trạm (kết quả cũ: chạy + chờ)
        rows = [x for x in rv.get('agv') or [] if x['nhom'] == kind and x['tang'] == floor]
        return len(rows), (mean([x.get('hieu_suat', x['lam_viec'] + x.get('cho', 0.0)) for x in rows]) or 0) / 100

    def agv_time(kind, floor):
        """Where the shift of one AGV of this group / floor goes (average per AGV; the rows add up to 100%)."""
        rows = [x for x in rv.get('agv') or [] if x['nhom'] == kind and x['tang'] == floor]
        if not rows or 'giao_thong' not in rows[0]:     # results of an older run: no breakdown recorded
            return []
        parts = [('% thời gian di chuyển hữu ích', 'lam_viec', 'Chạy có tải và không tải theo lệnh, gồm quay và nâng / hạ rack'),
                 ('% thời gian chờ traffic', 'giao_thong', 'Đứng chờ đường trống (nhường xe khác)'),
                 ('% thời gian đợi dưới rack chờ picking (tại trạm)', 'cho_pick', 'Đứng dưới rack ở trạm trong lúc công nhân pick')]
        if kind == 'P1':
            parts.append(('% thời gian đợi dưới rack kế tiếp (chờ trạm trống)', 'cho_ban_trong',
                          'Chờ ở chỗ chờ cạnh trạm' if vc.get('p1_racks_called_ahead') else 'Đã nâng sẵn rack kế tiếp ở kho, chờ rack trước rời trạm'))
        parts += [('% thời gian chờ khác trong nhiệm vụ', 'cho_khac', 'Chờ ô rack / trolley trống và các chờ còn lại khi đang có lệnh'),
                  ('% thời gian sạc trong ca', 'sac', None),
                  ('% thời gian rảnh', 'ranh', 'Không có lệnh')]
        return [row(c, g=(mean([x.get(k, 0.0) for x in rows]) or 0) / 100, i=note) for c, k, note in parts]

    def pick_time(floor):
        """Where the shift of one picker goes and how long one rack supply takes (goods-to-person visits)."""
        ops = [x for x in (rv.get('cong_nhan') or {}).get('P1', []) if x['tang'] == floor]
        v = (rv.get('p1_luot_rack') or {}).get(str(floor))
        if not ops or not v:
            return []
        share = lambda k: (mean([x[k] for x in ops]) or 0) / 100
        wait, rack = share('cho'), v['doi_rack_pct'] / 100
        return [row('% thời gian nhặt hàng (OP)', g=share('lam_viec'), i='Lấy hộp vào thùng, lấy thùng rỗng và đặt thùng xong sang bên'),
                row('% thời gian đợi AGV (OP)', g=wait, i='Trạm đứng chờ AGV mang rack hoặc đổi trolley'),
                row('% thời gian đợi AGV — trong đó đợi rack', g=min(rack, wait)),
                row('% thời gian đợi AGV — trong đó đợi trolley', g=max(0.0, wait - rack)),
                row('% thời gian rảnh (OP)', g=share('ranh')),
                row('Thời gian pick xong 1 nhiệm vụ cấp rack (rack đứng tại trạm)', f=round(v['pick_s'], 1), h='giây / lượt'),
                row('Thời gian đợi rack trung bình (trạm chờ trước mỗi lượt)', f=round(v['doi_rack_s'], 1), h='giây / lượt'),
                row('Thời gian trọn 1 nhiệm vụ cấp rack của AGV (đi lấy → pick → trả rack về kho)',
                    f=round(v['nhiem_vu_s'], 1) if v['nhiem_vu_s'] else None, h='giây / lượt')]

    def bottleneck(floor):
        """One rack cycle of one picking desk in seconds against the cycle the target needs, and the AGV legs behind the wait."""
        ops = [x for x in (rv.get('cong_nhan') or {}).get('P1', []) if x['tang'] == floor]
        v = (rv.get('p1_luot_rack') or {}).get(str(floor))
        if not ops or not v or 'cho_ra_s' not in v or not v.get('luot_yeu_cau_tram'):
            return []
        done = v['luot'] / v['so_tram']; need = v['luot_yeu_cau_tram']
        cycle, target = v['ky_s'] / done, v['ky_s'] / need
        share = lambda k: (mean([x[k] for x in ops]) or 0) / 100
        wait = v['doi_rack_s']; pick = v['pick_s']
        trolley = max(0.0, (share('cho') - v['doi_rack_pct'] / 100) * cycle)
        after = max(0.0, share('lam_viec') * cycle - pick)
        idle = max(0.0, cycle - pick - after - wait - trolley)
        def sec(c, x, note=None, base=True):
            return row(c, f=round(x, 1), g=x / cycle if base else None, h='giây / lượt', i=note)
        return ([row('Số lượt rack mỗi trạm trong kỳ', f=round(done, 1), h='lượt / trạm', i=f'Cần {need:.0f} lượt', tone='ok' if done >= need * ratio else 'bad'),
                row('Chu kỳ 1 lượt rack tại trạm', f=round(cycle, 1), h='giây / lượt', i=f'Cần ≤ {target:.0f} giây để đủ {need:.0f} lượt',
                    tone='ok' if cycle <= target / ratio else 'bad'),
                sec('  Chu kỳ gồm: pick khi rack đứng tại trạm', pick),
                sec('  Chu kỳ gồm: đóng nốt thùng sau khi rack rời', after),
                sec('  Chu kỳ gồm: đợi đổi trolley', trolley),
                sec('  Chu kỳ gồm: đợi rack', wait, 'Phần lớn nhất ngoài thao tác của công nhân' if wait > max(trolley, idle) else None),
                sec('  Chu kỳ gồm: rảnh', idle),
                sec('    Đợi rack: rack chưa rời kho (AGV còn đang đi lấy)', v['wait_not_left_s'], base=False),
                sec('    Đợi rack: rack đã rời kho (đang chở ra / đang đưa vào vị trí pick)', wait - v['wait_not_left_s'], base=False),
                sec('AGV: chờ có xe nhận lệnh', v['cho_xe_s'], base=False),
                sec('AGV: chạy không tải đi lấy rack', v['di_lay_s'], base=False),
                sec('AGV: chờ trạm trống (ở chỗ chờ cạnh trạm)' if v.get('goi_truoc') else 'AGV: đứng ở kho chờ trạm trống', v['cho_tram_s'], base=False),
                sec('AGV: chở rack từ kho ra trạm', v['cho_ra_s'], f"Trong đó chờ traffic {v['cho_ra_traffic_s']:.0f} giây", base=False)]
                + ([sec('AGV: đưa rack từ chỗ chờ vào vị trí pick', v['doi_vao_s'], base=False)] if v.get('goi_truoc') else []))

    def route(code, floor):
        x = routes.get(code)
        return (x['theo_tang'].get(str(floor), 0) / n) if x else None

    # ---- one row: C label, D customer, E proposal, F simulated, G utilisation, H unit, I note, style of I / G
    def row(c, d=None, e=None, f=None, g=None, h=None, i=None, tone=None, top=False):
        return dict(c=c, d=d, e=e, f=f, g=g, h=h, i=i, tone=tone, top=top)

    def cap(c, f, h, i=None, d=None, e=None):
        """Capacity row of a group (always visible in the detail sheets)."""
        return row(c, d, e, f, None, h, i, top=True)

    def eff(c, u, i=None, tone=None):
        """Utilisation row of a group (always visible); note = busy() text when not given."""
        if u is None:
            return row(c, i='—', top=True)
        if i is None:
            i, tone = busy(u)
        return row(c, g=u, i=i, tone=tone, top=True)

    equip = {'B': [], 'C': [], 'D': []}      # area -> [(units, utilisation)] of its equipment (summary: area utilisation)

    def trips(code_r, code_t, f):
        r_, t_ = route(code_r, f) or 0, route(code_t, f) or 0
        return cap('Công suất vận chuyển', r_ + t_, 'chuyến / ca', f'{r_:,.0f} chuyến rack + {t_:,.0f} chuyến trolley')

    def req(c, d, e, f, h):
        """Customer requirement: Đạt / Chưa đạt against the requirement (threshold `ratio`)."""
        ok = f is not None and d and f / d >= ratio - 1e-9
        return row(c, d, e, f, None, h, 'Đạt' if ok else 'Chưa đạt', 'ok' if ok else 'bad', top=True)

    def busy(u):
        if u >= UTIL_HIGH:
            return f'Bận {u:.1%}; sát giới hạn', 'bad'
        return (f'Bận {u:.1%}; còn dư địa', 'util') if u >= UTIL_LOW else (f'Bận {u:.1%}; mức sử dụng thấp', 'util')

    def util_row(c, f, u, h):
        note, tone = busy(u)
        return row(c, None, None, f, u, h, note, tone)

    def limit(c, e, f, h, run=None, where=''):
        """Equipment limit of the proposal; `run` = speed the simulation really uses there."""
        note = f'Giới hạn thiết bị; {where} vận hành {run:g} m/s'.replace('.', ',') if run is not None else None
        return row(c, None, e, run if run is not None else f, None, h, note)

    def not_sim(c, d=None, e=None, h=None):
        return row(c, d, e, None, None, h, 'Không mô phỏng')

    agv_max = 2.0                 # AGV Latent, proposal slide 81
    latent = spec.get('latent_agv') or {}
    rack = spec.get('rack') or {}
    tote = spec.get('tote') or {}
    trolley = spec.get('trolley') or {}
    u1_speed, u2_speed, p1_speed = (float(vc.get(k) or 0) for k in ('u1_agv_speed', 'u2_agv_speed', 'p1_agv_speed'))
    areas = []

    # ================================================================ Chung
    areas.append(('Chung (toàn hệ thống)', [(None, [
        row('Số ca làm việc mỗi ngày', 1, 1, 1, h='ca / ngày'),
        row('Thời gian làm việc mỗi ca', 8, 8, S / 3600, h='giờ'),
        row('Số ngày mô phỏng liên tục', f=n, h='ngày'),
        not_sim('Số lượng SKU', carton.get('sku_count', 13000), carton.get('sku_count', 13000), 'SKU'),
        not_sim('Tỉ lệ SKU là thuốc', carton.get('drug_pct', 60), h='%'),
        not_sim('Tỉ lệ SKU non thuốc', carton.get('non_drug_pct', 40), h='%'),
    ])]))

    # ================================================================ B. Inbound
    sorting_tb = (mb.get('sorting') or {}).get('thiet_bi') or {}
    ops_util = next((x['lam_viec'] / 100 for x in r['nguon_luc'] if x['ten'] == 'Công nhân bốc hàng lẻ'), None)
    groups = [('THÔNG TIN CHUNG', [
        row('Phạm vi', i='Khu vực vận chuyển hàng lẻ (W2) → băng tải belt thẳng → băng tải xoắn ốc → Trạm inbound Rack 01 (unpack box sau sorting) → '
                         'AGV đưa rack hộp thuốc về khu lưu trữ → AGV đưa trolley thùng carton trống về Khu vực tập kết (06)'),
        req('Số lượng pallet lẻ loại 2 / ca', 120, 120, per_shift('sorting', 'pallet_het'), 'pallet / ca'),
        req('Số lượng thùng carton lẻ loại 2, vận chuyển bằng băng tải', 3600, 3600, per_shift('sorting', 'thung_den_tang'), 'thùng / ca'),
        row('Số thùng carton trên 1 pallet lẻ loại 2', None, 30,
            plan['thung_le'] / plan['pallet_sorting'] if plan.get('pallet_sorting') else None, h='thùng / pallet'),
        row('Kích thước thùng carton lớn nhất (D×R×C)', '770×465×570', '770×465×570', sim_carton, h='mm',
            i='Mô phỏng toàn bộ bằng thùng lớn nhất' if sim_carton == '770×465×570' else None),
        row('Kích thước thùng carton nhỏ nhất (D×R×C)', '173×85×72', '173×85×72', sim_carton, h='mm'),
        not_sim('Khối lượng thùng carton nhỏ nhất', carton.get('min_weight_kg', .23), carton.get('min_weight_kg', .23), 'kg'),
        not_sim('Khối lượng thùng carton lớn nhất', carton.get('max_weight_kg', 42), carton.get('max_weight_kg', 42), 'kg'),
        row('Thời gian thao tác: mở 1 thùng', f=vc.get('u1_open_carton_s'), h='giây'),
        row('Thời gian thao tác: lấy 1 hộp vào tote', f=vc.get('u1_pick_box_s'), h='giây'),
        row('Số hộp thuốc trong 1 thùng (lấy từng hộp vào tote)', f=vc.get('units_per_carton'), h='hộp / thùng'),
        row('Kích thước rack chứa tote (D×R×C)', None, '1200×800×1700', dims(rack.get('dimensions_mm')), h='mm'),
        row('Số tầng của rack', None, 4, rack.get('shelves'), h='tầng'),
        row('Kích thước tote (D×R×C)', None, '600×400×300', dims(tote.get('dimensions_mm')), h='mm'),
        row('Số tote trên 1 rack', f=rack.get('totes', tb_v.get('thung_moi_rack_u1')), h='tote / rack'),
        row('Loại AGV', None, 'AGV Latent (nâng rack)', 'AGV Latent (nâng rack)'),
        limit('Tốc độ AGV (tối đa)', agv_max, agv_max, 'm/s', u1_speed, 'unpack box sau sorting'),
        row('Tải trọng AGV (tối đa)', None, 600, latent.get('rated_payload_kg'), h='kg'),
        row('Thời gian AGV hoạt động liên tục (tối đa)', None, 8, base.get('agv_continuous_hours_max'), h='giờ'),
        row('Thời gian sạc AGV (tối đa)', None, 2, base.get('agv_charge_hours_max'), h='giờ'),
        row('Kích thước trolley chứa thùng carton trống (D×R×C)', None, '1200×800×1700', dims(trolley.get('dimensions_mm')), h='mm'),
        row('Sức chứa 1 trolley', f=trolley.get('carton_capacity', tb_v.get('suc_chua_trolley')), h='thùng'),
    ])]
    lo, hi = (so.get('loose_unpack_s_range') or [None, None])[:2]
    groups.append(('Trạm unpack pallet lẻ', [
        cap('Công suất unpack box (bốc thùng lên băng tải)', ((mb.get('sorting') or {}).get('tong') or {}).get('thung_len_bang', 0) / n, 'thùng / ca'),
        eff('Hiệu suất làm việc của công nhân', ops_util, 'Tỉ lệ thời gian làm việc sinh công hữu ích'),
        row('Số lượng công nhân bốc thùng lên băng (W2)', f=sorting_tb.get('cong_nhan', so.get('operator_count')), h='người'),
        row('Số lượng vị trí buffer đặt pallet lẻ cấp lên băng tải', f=sorting_tb.get('vi_tri', so.get('spot_count')), h='vị trí'),
        row('Thời gian thao tác: bốc 1 thùng lên băng', f=f'{lo:.1f}–{hi:.1f}' if lo is not None else None, h='giây'),
    ]))
    belt_speed = so.get('carton_conveyor_speed')

    pitch = float(so.get('carton_belt_pitch_m') or .6)
    belt_cap = (float(belt_speed) * S / pitch) if belt_speed else None      # cartons / shift at minimum spacing

    def belt_rows(key, boxes):
        """Cartons carried per shift and the share of the belt capacity they use (capacity = speed x shift / spacing).
        The time with at least one carton on the belt is kept as a note: with a carton every few tens of seconds it
        saturates near the working time and does not show the load."""
        occ = (belts.get(key) or {}).get('occupancy_pct')
        equip['B'].append((1, occ / 100 if occ is not None else None))
        rows = [cap('Công suất vận chuyển box', boxes, 'thùng / ca'),
                eff('Hiệu suất làm việc của băng tải', occ / 100 if occ is not None else None, 'Tỉ lệ thời gian có hàng trên băng trong ca')]
        if belt_cap:
            rows.append(row('Năng lực vận chuyển tối đa của băng tải', f=belt_cap, h='thùng / ca',
                            i=f'Thùng xếp sát nhau: {float(belt_speed):g} m/s, cách {pitch:g} m; đang dùng {boxes / belt_cap:.0%} năng lực'))
        return rows

    for k, f in enumerate(floors[1:], 1):
        # spiral k (floor k -> k+1) carries the cartons of every floor above it: spiral 1 > spiral 2 > spiral 3
        carried = sum(per_floor.get(g, {}).get('u1_den', 0) for g in floors if g >= f) / n
        groups.append((f'Băng tải xoắn {k}', belt_rows(f'spiral_{k}', carried) + [
            row('Chiều cao băng tải (so với mặt đất)', None, {2: 5.1, 3: 9.6, 4: 14.3}.get(f),
                levels[f - 1] + BELT_HEIGHT_M if len(levels) >= f else None, h='m'),
            row('Tốc độ băng tải', None, 1, belt_speed, h='m/s')]))
    div = spec.get('diverter') or {}
    for f in floors:
        groups.append((f'Hệ băng tải sorting {f} (tầng {f})' if f == 1 else f'Băng tải sorting {f} (tầng {f})',
                       belt_rows(f'sorting_{f}', per_floor.get(f, {}).get('u1_den', 0) / n) + [
            row('Tốc độ băng tải belt thẳng (tối đa)', None, 1, belt_speed, h='m/s'),
            row('Hệ chuyển hướng: tốc độ', None, 1, so.get('diverter_speed_mps', div.get('speed_mps')), h='m/s'),
            row('Hệ chuyển hướng: thời gian nâng', None, 5,so.get('diverter_raise_s', div.get('raise_s')), h='giây')]))
    for f in floors:
        cnt, u = group_util('U1', f)
        note, tone = busy(u)
        groups.append((f'unpack box sau sorting — tầng {f}', [
            cap('Công suất unpack box', per_floor.get(f, {}).get('u1_boc', 0) / n, 'thùng / ca'),
            eff('Hiệu suất làm việc của công nhân', u),
            row('Số trạm unpack', f=tb_v.get('nhanh_u1'), h='trạm'),
            row('Số lượng công nhân', None, 6, cnt * max(1, int(vc.get('u1_workers_per_station') or 1)), h='người')]))
    for f in floors:
        cnt, u = agv_util('U1', f)
        note, tone = busy(u)
        equip['B'].append((cnt, u))
        groups.append((f'Lộ tuyến vận chuyển Rack về khu lưu trữ carton {f}', [
            trips('UNP-U1R', 'UNP-U1T', f),
            eff(f'Hiệu suất AGV ({cnt} xe)', u),
            row('Số AGV', f=cnt, h='xe / tầng'),
            *agv_time('U1', f),
            row('Số chuyến AGV đưa rack hộp thuốc về khu lưu trữ carton', f=route('UNP-U1R', f), h='chuyến / ca'),
            row('Số chuyến AGV đưa trolley thùng carton trống về Khu vực tập kết carton trống', f=route('UNP-U1T', f), h='chuyến / ca'),
            row('Loại AGV', None, 'AGV Latent (nâng rack)', 'AGV Latent (nâng rack)'),
            row('Vận tốc AGV vận hành', None, agv_max, u1_speed, h='m/s'),
            row('Tải trọng AGV (tối đa)', None, 600, latent.get('rated_payload_kg'), h='kg'),
            row('Số ô tập kết trolley', f=tb_v.get('o_k06'), h='ô')]))
    areas.append(('B. Khu vực Inbound', groups))

    # ================================================================ C. Storage
    cap_slots = tk.get('suc_chua') or r.get('co_so_gp', {}).get('warehouse_capacity')
    warehouse_layout = r.get('warehouse_layout') or {}
    rack_positions = warehouse_layout.get('rack_positions_per_level') or tb_k.get('o_ke_moi_tang')
    rack_dimensions = warehouse_layout.get('rack_dimensions_m') or (spec.get('storage') or {}).get('dimensions_m') or [None, None]
    fk = spec.get('forklift') or {}
    one_shift = n < 5
    groups = [('THÔNG TIN CHUNG', [
        row('Phạm vi', i='Buffer nhập kho → xe nâng → thang nâng nhập → 4-Way Shuttle → hệ rack → thang nâng xuất → cổng xuất tầng → '
                         'unpack box sau xuất kho — vận chuyển pallet → unpack box sau xuất kho → AGV đưa rack hộp thuốc về khu lưu trữ → '
                         'AGV đưa trolley thùng carton trống về Khu vực tập kết (06)'),
        req('Tần suất nhập kho (pallet chẵn + pallet lẻ loại 1)', 280, 280, tg_k.get('nhap_cat', 0) / n, 'pallet / ca'),
        req('Tần suất xuất kho', 400, 400, tg_k.get('xuat_ra_cong', 0) / n, 'pallet / ca'),
        row('   trong đó: lệnh xuất bóc hết pallet', f=tg_k.get('xuat_het', 0) / n, h='pallet / ca'),
        row('   trong đó: lệnh xuất tạm (bóc một phần rồi hoàn kho)', f=tg_k.get('xuat_tam', 0) / n, h='pallet / ca'),
        row('Số lượng vị trí lưu trữ theo mặt bằng', 9500, 10368,
            rack_positions * tb_k['tang_kho'] if warehouse_layout else cap_slots, h='vị trí'),
        row('Số lượng cửa nhập', None, 2, tb_k.get('thang_nhap')),
        row('Số lượng cửa xuất', None, 8, (tb_k.get('thang_xuat') or 0) * (tb_k.get('tang_xuat') or 0) or None),
        row('Chiều cao kho tận dụng (chiều cao thông thủy)', 18, 17, max(base.get('storage_levels') or [16.3]), h='m'),
        row('Kích thước pallet loại thấp (D×R×C)', '1000×1200×1400', '1000×1200×1400', '1000×1200×1400', h='mm'),
        row('Kích thước pallet loại cao (D×R×C)', '1000×1200×1700', '1000×1200×1700', '1000×1200×1700', h='mm'),
        row('Khối lượng pallet (nhẹ nhất)', 800, None, '—', h='kg'),
        row('Khối lượng pallet (nặng nhất)', 1000, 1000, '—', h='kg'),
        # Outbound picks any available pallet (no FEFO logic) and one shift cannot show the storage time: not simulated.
        row('Quy tắc xuất kho', 'FEFO', 'FEFO', i='Không mô phỏng'),
        row('Thời gian lưu kho', 5, 5, '—', h='ngày', i='Không mô phỏng'),
        limit('Tốc độ AGV forklift tối đa', 1.5, 1.5, None, fork.get('speed_mps'), 'unpack'),
        row('Tải trọng AGV forklift tối đa', None, 1600, fk.get('rated_payload_kg'), h='kg'),
        row('Chiều cao AGV forklift nâng pallet tối đa', None, 3000, fk.get('max_lift_mm'), h='mm'),
        row('Thời gian AGV forklift hoạt động liên tục (tối đa)', None, 8, fork.get('duty_hours'), h='giờ'),
        row('Thời gian AGV forklift sạc (tối đa)', None, 3, fork.get('charge_hours'), h='giờ'),
    ])]
    buf, o_buf = rk.get('buffer') or {}, tb_k.get('o_buffer') or 8
    peak = buf.get('max')
    groups.append(('Buffer nhập kho', [
        cap('Công suất (pallet qua buffer vào kho)', tg_k.get('nhap_cat', 0) / n, 'pallet / ca'),
        eff('Hiệu suất sử dụng ô buffer (lúc cao nhất)', peak / o_buf if peak is not None else None,
            f'Cao nhất {peak}/{o_buf} ô có pallet cùng lúc; ' + ('chưa đầy' if peak < o_buf else 'đã đầy') if peak is not None else None,
            'ok' if peak is not None and peak < o_buf else 'bad'),
        row('Số vị trí tối đa có pallet tại cùng 1 thời điểm', f=peak, h='ô',
            i=(f'Chiếm dụng cao nhất {peak}/{o_buf} ô; ' + ('chưa đầy' if peak < o_buf else 'đã đầy')) if peak is not None else None,
            tone='ok' if peak is not None and peak < o_buf else 'bad'),
        row('Số ô buffer', f=o_buf, h='ô'),
        row('Thời gian pallet nằm ở buffer chờ xe nâng (trung bình)', f=(ck.get('nhap_cho_xe_nang') or {}).get('tb'), h='phút'),
    ]))
    for k, a in enumerate(rk.get('xe_nang') or [], 1):
        note, tone = busy(a['lam_viec'] / 100)
        equip['C'].append((1, a['lam_viec'] / 100))
        groups.append((f'Xe nâng {k} (buffer → băng tải inbound)', [
            cap('Công suất vận chuyển', a['chuyen'] / n, 'pallet / ca'),
            eff('Hiệu suất xe nâng', a['lam_viec'] / 100),
            row('Tốc độ xe nâng người lái (tối đa)', None, 1.5, kh.get('agv_speed'), h='m/s'),
            row('Quãng đường di chuyển', f=a['quang_duong_m'] / n, h='m / ca')]))
    lifts = {x['id']: x for x in rk.get('thang') or []}
    lift_spec = spec.get('lift') or {}
    for k, lid in enumerate(sorted(x for x in lifts if x.startswith('in_')), 1):
        x = lifts[lid]
        note, tone = busy(x['lam_viec'] / 100)
        equip['C'].append((1, x['lam_viec'] / 100))
        rows = [cap('Công suất (pallet đưa lên kệ)', x['nhap'] / n, 'pallet / ca'),
                eff('Hiệu suất thang nâng', x['lam_viec'] / 100),
                row('Tốc độ nâng (tối đa)', None, 1, kh.get('lift_speed'), h='m/s'),
                row('Tải trọng', None, 1000, lift_spec.get('rated_payload_kg'), h='kg'),
                row('Số điểm dừng', None, 9, lift_spec.get('stops'), h='tầng'),
                row('Tốc độ băng tải xích của thang (tối đa)', None, .27, kh.get('conveyor_speed'), h='m/s')]
        if k == 1 and ck.get('nhap_cho_thang'):
            rows.append(row('Thời gian pallet chờ thang (trung bình)', f=ck['nhap_cho_thang']['tb'] * 60, h='giây'))
        groups.append((f'Thang nâng nhập {k} (cổng nhập {k})', rows))
    store = spec.get('storage') or {}
    fill = tk['cuoi'] / cap_slots if cap_slots else None
    groups.append(('Hệ rack lưu trữ', [
        row('Sức chứa vận hành trong mô phỏng', None, None, cap_slots, h='vị trí', top=True),
        eff('Tỉ lệ lấp đầy cuối kỳ', fill, f'Còn {cap_slots - tk["cuoi"]:,} vị trí trống' if cap_slots else None, 'util'),
        row('   vị trí pallet cao 1400 mm', None, 2304, None if warehouse_layout else store.get('low_slots'), h='vị trí'),
        row('   vị trí pallet cao 1700 mm', None, 8064, None if warehouse_layout else store.get('high_slots'), h='vị trí'),
        row('Số tầng lưu trữ', None, 9, tb_k.get('tang_kho'), h='tầng'),
        row('Số vị trí mỗi tầng theo mặt bằng', None, 1152, rack_positions, h='vị trí'),
        row('Tải trọng mỗi vị trí', None, 1000, store.get('rated_slot_payload_kg'), h='kg'),
        row('Chiều dài khu lưu trữ', None, 50, rack_dimensions[0], h='m'),
        row('Chiều rộng khu lưu trữ', None, 52.6, rack_dimensions[1], h='m'),
        row('Tồn kho đầu kỳ', f=tk['dau'], h='pallet', i=f"Sau {'ca' if n == 1 else f'{n} ca'} tăng {tk['cuoi'] - tk['dau']:+,} vị trí có pallet"),
        row('Tồn kho cuối kỳ', f=tk['cuoi'], h='pallet'),
        row('Thời gian từ buffer tới khi pallet cất xong lên kệ (trung bình)', f=(ck.get('nhap_buffer_den_cat') or {}).get('tb'), h='phút'),
    ]))
    shuttles = [s for s in rk.get('shuttle') or [] if s['id'] != 'shuttle_9'] or rk.get('shuttle') or []
    sh_u = (mean([s['lam_viec'] for s in shuttles]) or 0) / 100
    note, tone = busy(sh_u)
    sh_spec = spec.get('shuttle') or {}
    equip['C'].append((len(shuttles), sh_u))
    groups.append(('4-Way Shuttle', [
        cap('Công suất (pallet nhập + xuất + hoàn)', sum(s.get('nhap', 0) + s.get('xuat', 0) + s.get('hoan', 0) for s in shuttles) / n, 'pallet / ca'),
        eff(f'Hiệu suất shuttle ({len(shuttles)} xe)', sh_u),
        row('Số lượng shuttle', None, 10, tb_k.get('shuttle'), h='xe'),
        row('Tốc độ di chuyển (tối đa)', None, 1.5, kh.get('shuttle_speed'), h='m/s'),
        row('Gia tốc (tối thiểu)', None, .3, kh.get('shuttle_acceleration', .3), h='m/s²'),
        row('Tải trọng tối đa', None, 1000, sh_spec.get('rated_payload_kg'), h='kg'),
        row('Chiều cao nâng', None, 30, sh_spec.get('lift_mm'), h='mm'),
        row('Thời gian chạy liên tục trước khi sạc', f=kh.get('shuttle_continuous_hours'), h='giờ'),
        row('Thời gian sạc', f=kh.get('shuttle_charge_hours'), h='giờ'),
    ]))
    for k, lid in enumerate(sorted(x for x in lifts if x.startswith('out_')), 1):
        x = lifts[lid]
        note, tone = busy(x['lam_viec'] / 100)
        equip['C'].append((1, x['lam_viec'] / 100))
        rows = [cap('Công suất (pallet đưa ra cổng tầng)', x['xuat'] / n, 'pallet / ca'),
                eff('Hiệu suất thang nâng', x['lam_viec'] / 100),
                row('Số pallet hoàn đưa về kệ', f=x['hoan'] / n, h='pallet / ca'),
                row('Tốc độ nâng (tối đa)', None, 1, kh.get('lift_speed'), h='m/s'),
                row('Tải trọng', None, 1000, lift_spec.get('rated_payload_kg'), h='kg'),
                row('Tốc độ băng tải xích của thang (tối đa)', None, .27, kh.get('conveyor_speed'), h='m/s')]
        if k == 1 and ck.get('xuat_cho_thang'):
            rows.append(row('Thời gian pallet chờ thang (trung bình)', f=ck['xuat_cho_thang']['tb'] * 60, h='giây'))
        groups.append((f'Thang nâng xuất {k}', rows))
    groups.append(('Cổng xuất tại 4 tầng', [
        cap('Công suất (pallet kéo khỏi cổng)', sum(per_floor.get(f, {}).get('z05_keo', 0) for f in floors) / n, 'pallet / ca'),
        row('Số cổng xuất (2 cổng / tầng)', None, 8, (tb_k.get('thang_xuat') or 0) * (tb_k.get('tang_xuat') or 0) or None, h='cổng'),
        *[row(f'Tầng {f}: số pallet được kéo khỏi cổng', f=per_floor.get(f, {}).get('z05_keo', 0) / n, h='pallet / ca') for f in floors],
        row('Thời gian từ lúc có lệnh xuất tới khi pallet ra cổng tầng (trung bình)', f=(b.get('lenh_den_cong_phut') or {}).get('tb'), h='phút'),
        row('Thời gian pallet nằm ở cổng chờ được kéo đi (trung bình)', f=(b.get('cong_cho_z05_keo_s') or {}).get('tb'), h='giây'),
    ]))
    recs = fork.get('records') or []
    zb = r.get('z05_buffer') or {}
    for f in floors:
        u = sum(x['end_s'] - x['start_s'] for x in recs if x.get('floor') == f and x.get('kind') == 'task') / period
        note, tone = busy(u)
        equip['C'].append((fork.get('vehicles_per_floor') or 1, u))
        groups.append((f'unpack box sau xuất kho — vận chuyển pallet — tầng {f}', [
            cap('Công suất vận chuyển', per_floor.get(f, {}).get('z05_keo', 0) / n, 'pallet / ca'),
            eff('Hiệu suất AGV Forklift', u),
            row('Số AGV Forklift', f=fork.get('vehicles_per_floor'), h='xe / tầng'),
            row('Thiết bị đưa pallet từ cổng kho ra trạm unpack', None, 'AGV Forklift', 'AGV Forklift' if fork else 'Công nhân + xe nâng tay'),
            row('Vận tốc AGV Forklift vận hành', f=fork.get('speed_mps'), h='m/s'),
            row('Số pallet vận chuyển', f=per_floor.get(f, {}).get('z05_keo', 0) / n, h='pallet / ca'),
            row('Buffer xuất kho: số vị trí pallet cạnh trạm unpack', f=zb.get('per_floor'), h='pallet / tầng',
                i=f"{zb.get('per_spot')} vị trí / trạm (đánh dấu của khách hàng 08/12/2026, tọa độ giả định). AGV Forklift đặt pallet vào vị trí trống, công nhân bóc tại chỗ"),
            row('Buffer xuất kho: số pallet chờ nhiều nhất cùng lúc', f=(zb.get('max_waiting') or {}).get(str(f), 0),
                g=((zb.get('max_waiting') or {}).get(str(f), 0) / zb['per_floor']) if zb.get('per_floor') else None, h='pallet',
                i=('Buffer đã đầy, kho có lúc phải chờ' if zb.get('per_floor') and (zb.get('max_waiting') or {}).get(str(f), 0) >= zb['per_floor'] - zb['per_floor'] // max(1, zb.get('per_spot') or 1)
                   else 'Buffer chưa đầy'))]))
    for f in floors:
        cnt, u = group_util('U2', f)
        note, tone = busy(u)
        groups.append((f'unpack box sau xuất kho — tầng {f}', [
            cap('Công suất unpack box', per_floor.get(f, {}).get('u2_boc', 0) / n, 'thùng / ca'),
            eff('Hiệu suất làm việc của công nhân', u),
            row('Số công nhân', f=cnt * max(1, int(vc.get('u2_workers_per_station') or 1)), h='người'),
            row('Số trạm', f=tb_v.get('tram_u2'), h='trạm'),
            row('Vị trí rack + trolley dự phòng tại mỗi trạm (giả định, bản vẽ chưa có)', f='Có' if vc.get('u2_spare_rack_trolley') else 'Không',
                i='Rack / trolley đầy thì làm tiếp trên cái dự phòng, AGV đổi phía sau' if vc.get('u2_spare_rack_trolley') else None),
            row('Số thùng carton unpack', f=per_floor.get(f, {}).get('u2_boc', 0) / n, h='thùng / ca'),
            row('Số hộp thuốc trong 1 thùng (lấy từng hộp vào tote)', f=vc.get('units_per_carton'), h='hộp / thùng'),
            row('Thời gian thao tác: mở 1 thùng', f=vc.get('u2_open_carton_s'), h='giây'),
            row('Thời gian thao tác: lấy 1 hộp vào tote', f=vc.get('u2_pick_box_s'), h='giây'),
            row('Số tote trên 1 rack', f=rack.get('totes', tb_v.get('thung_moi_rack_u2')), h='tote / rack')]))
    groups.append(('AGV khu unpack box sau xuất kho - Thông tin chung', [
        row('Loại AGV', None, 'AGV Latent (nâng rack)', 'AGV Latent (nâng rack)'),
        row('Tốc độ (tối đa)', None, agv_max, u2_speed, h='m/s'),
        row('Tải trọng tối đa', None, 600, latent.get('rated_payload_kg'), h='kg'),
        row('Thời gian hoạt động liên tục (tối đa)', None, 8, base.get('agv_continuous_hours_max'), h='giờ'),
        row('Thời gian sạc (tối đa)', None, 2, base.get('agv_charge_hours_max'), h='giờ'),
        row('Kích thước rack chứa tote (D×R×C)', None, '1200×800×1700', dims(rack.get('dimensions_mm')), h='mm'),
        row('Kích thước trolley chứa thùng carton trống (D×R×C)', None, '1200×800×1700', dims(trolley.get('dimensions_mm')), h='mm'),
    ]))
    for f in floors:
        cnt, u = agv_util('U2', f)
        note, tone = busy(u)
        equip['C'].append((cnt, u))
        groups.append((f'Lộ tuyến vận chuyển rack về khu lưu trữ — tầng {f}', [
            trips('UNP-U2R', 'UNP-U2T', f),
            eff(f'Hiệu suất AGV ({cnt} xe)', u),
            row('Số AGV', f=cnt, h='xe'),
            *agv_time('U2', f),
            row('Số chuyến đưa rack hộp thuốc về khu lưu trữ', f=route('UNP-U2R', f), h='chuyến / ca'),
            row('Số chuyến đưa trolley thùng carton trống về Khu vực tập kết (06)', f=route('UNP-U2T', f), h='chuyến / ca')]))
    areas.append(('C. Khu vực lưu trữ', groups))

    # ================================================================ D. Picking
    pack = int(vc.get('units_per_pack_carton') or 0)
    p1_out = per_shift('van_chuyen', 'p1_dong_goi')
    boxes = p1_out * pack if p1_out is not None and pack else None
    walk = r.get('p1_walking') or {}
    p1_people = len((rv.get('cong_nhan') or {}).get('P1', [])) * max(1, int(vc.get('p1_workers_per_station') or 1))
    walk_pct = (100 * sum(x['walking_s'] for x in walk.get('records') or []) / (p1_people * period)) if walk.get('records') and p1_people else None
    store_out = rv.get('kho_luu_tru') or {}
    out_boxes = sum(store_out['ra']['lo']) / n if store_out.get('ra') else None
    gp_st = (r.get('co_so_gp') or {}).get('proposal_picking_stations_per_floor', 30)
    per_h = boxes / (S / 3600) if boxes else None
    groups = [('THÔNG TIN CHUNG', [
        row('Phạm vi', i='AGV đưa rack hộp thuốc từ khu lưu trữ ra khu vực picking → AGV đưa trolley thùng carton trống ra Trạm Picking → '
                         'OP khu vực picking tại trạm'),
        req('Năng suất soạn hàng (hộp thuốc / ngày)', 800000, 800000, boxes, 'hộp / ngày'),
        row('Năng suất soạn hàng (hộp thuốc / giờ)', None, 100000, per_h, h='hộp / giờ', top=True,   # same threshold as the per-day row
            i=(f'{"Đạt" if per_h / 100000 >= ratio - 1e-9 else "Khác GP"}: {per_h / 100000:.1%} so với GP; trung bình cả ca'.replace('.', ',')
               if per_h else 'Khác GP'), tone='ok' if per_h and per_h / 100000 >= ratio - 1e-9 else 'warn'),
        row('Số order line mỗi ngày', 200000, 200000, '—', h='order line / ngày', i='Chờ làm rõ', tone='warn'),
        row('Thời gian đi bộ của OP (hiện tại 60%)', 60, 10, walk_pct, h='% thời gian làm việc',
            i=('Đạt' if walk_pct <= 10 else 'Chưa đạt') if walk_pct is not None else None,
            tone=('ok' if walk_pct <= 10 else 'bad') if walk_pct is not None else None),
        row('Sai lệch đơn hàng', 0.8, 0.01, '—', h='%'),
        row('Kích thước hộp thuốc lớn nhất (D×R×C)', '800×700×260', '800×700×260', MODEL_BOX_MM, h='mm', i='Hộp đơn trong cụm 2×2 của mô hình'),
        row('Kích thước hộp thuốc nhỏ nhất (D×R×C)', '14×30×18', '14×30×18', MODEL_BOX_MM, h='mm', i='Hộp đơn trong cụm 2×2 của mô hình'),
        not_sim('Khối lượng hộp thuốc nhỏ nhất', .01, .01, 'kg'),
        not_sim('Khối lượng hộp thuốc lớn nhất', 19, 19, 'kg'),
        row('Kích thước trolley (D×R×C)', None, '1200×800×1700', dims(trolley.get('dimensions_mm')), h='mm'),
        row('Sức chứa 1 trolley', f=trolley.get('carton_capacity', tb_v.get('suc_chua_trolley')), h='thùng',
            i=f"3D vẽ tối đa {trolley.get('visible_carton_slots', 20)} thùng / trolley"),
        row('Sức chứa 1 trolley thành phẩm', f=trolley.get('finished_carton_capacity'), h='thùng',
            i=f"3D vẽ tối đa {trolley.get('visible_carton_slots', 20)} thùng / trolley"),
        row('Số ô tập kết trolley mỗi tầng', f=tb_v.get('o_k06'), h='ô'),
    ]), ('AGV khu Picking — thông số chung (AGV Latent)', [
        row('Loại AGV', None, 'AGV Latent (nâng rack)', 'AGV Latent (nâng rack)'),
        row('Tốc độ (tối đa)', None, agv_max, p1_speed, h='m/s'),
        row('Tải trọng tối đa', None, 600, latent.get('rated_payload_kg'), h='kg'),
        row('Thời gian hoạt động liên tục (tối đa)', None, 8, base.get('agv_continuous_hours_max'), h='giờ'),
        row('Thời gian sạc (tối đa)', None, 2, base.get('agv_charge_hours_max'), h='giờ'),
        row('Số hộp thuốc AGV đưa từ khu lưu trữ ra Trạm Picking', 800000, None, out_boxes, h='hộp / ngày'),
        row('Số rack gọi trước mỗi trạm', f=vc.get('p1_racks_called_ahead') or 0, h='rack / trạm',
            i='Chờ ở chỗ chờ cạnh trạm (giả định, bản vẽ chưa có)' if vc.get('p1_racks_called_ahead') else 'Quy tắc cũ: rack kế tiếp chờ ở kho'),
        row('Thời gian đưa rack từ chỗ chờ vào vị trí pick (giả định)', f=vc.get('p1_rack_swap_in_s') if vc.get('p1_racks_called_ahead') else None, h='giây'),
        row('Hết trolley thùng trống vẫn nhặt tiếp (thùng dự phòng, giả định)', f='Có' if vc.get('p1_trolley_never_blocks') else 'Không'),
    ])]
    for f in floors:
        cnt, u = agv_util('P1', f)
        note, tone = busy(u)
        equip['D'].append((cnt, u))
        groups.append((f'Lộ tuyến cấp rack / trolley ra Trạm Picking — tầng {f}', [
            trips('PK-P1V' if routes.get('PK-P1V') else 'PK-P1R', 'PK-P1T', f),
            eff(f'Hiệu suất AGV ({cnt} xe)', u),
            row('Số AGV', f=cnt, h='xe'),
            *agv_time('P1', f),
            row('Số chuyến đưa rack hộp thuốc ra Trạm Picking (AGV chờ dưới gầm, rack về ô cũ)' if routes.get('PK-P1V') else
                'Số chuyến đưa rack hộp thuốc ra Trạm Picking', f=route('PK-P1V' if routes.get('PK-P1V') else 'PK-P1R', f), h='chuyến / ca'),
            row('Số chuyến đưa trolley thùng carton trống ra Trạm Picking', f=route('PK-P1T', f), h='chuyến / ca')]))
    for f in floors:
        cnt, u = group_util('P1', f)
        note, tone = busy(u)
        floor_cartons = per_floor.get(f, {}).get('p1_dong_goi', 0) / n
        ok = u * 100 >= 90
        groups.append((f'khu vực picking — tầng {f}', [
            cap('Công suất soạn hàng', floor_cartons * pack, 'hộp / ca', f'{floor_cartons:,.0f} thùng thành phẩm × {pack} hộp'),
            eff('Hiệu suất làm việc của OP', u, 'Đạt' if ok else f'Không đạt ({u:.1%} < 90%)', 'ok' if ok else 'bad'),
            row('Số trạm Picking', None, gp_st, tb_v.get('tram_p1'), h='trạm'),
            row('Số công nhân', f=cnt * max(1, int(vc.get('p1_workers_per_station') or 1)), h='người'),
            row('Số thùng thành phẩm đóng gói', f=floor_cartons, h='thùng / ca'),
            row('Số hộp thuốc đã soạn', f=floor_cartons * pack, h='hộp / ca'),
            row('Số hộp thuốc trong 1 thùng thành phẩm', f=pack, h='hộp / thùng'),
            row('Hiệu suất làm việc của OP (yêu cầu)', None, 90, u * 100, h='%'),
            *pick_time(f),
            row('Thời gian thao tác: đóng 1 hộp vào thùng', f=vc.get('p1_pack_unit_s'), h='giây'),
            row('Thời gian thao tác: lấy thùng rỗng + đặt thùng xong sang bên', f=vc.get('p1_carton_handle_s'), h='giây / thùng')]))
    for f in floors:
        rows = bottleneck(f)
        if rows:
            groups.append((f'Điểm nghẽn trạm picking — tầng {f}', rows))
    areas.append(('D. khu vực picking', groups))

    # ================================================================ layout (form agreed with the user 2026-12-06,
    # Bao_Cao_Tong_Hop_mẫu đã sửa.xlsx): Tong_Quan = capacity + one equipment utilisation per area; detail sheets show
    # the capacity and utilisation rows of every group, the other rows are grouped and collapsed (+ to open);
    # sheet 'Số lượng OP từng khu vực' = workers per area.
    thin, medium = Side(style='thin'), Side(style='medium')
    box = Border(left=thin, right=thin, top=thin, bottom=thin)
    fills = {'ok': PatternFill('solid', fgColor='E2F0D9'), 'bad': PatternFill('solid', fgColor='FFC7CE'),
             'warn': PatternFill('solid', fgColor='FFF2CC'), 'util': PatternFill('solid', fgColor='F2F2F2'),
             'util_g': PatternFill('solid', fgColor='EDEDED'), 'head': PatternFill('solid', fgColor='92D050'),
             'black': PatternFill('solid', fgColor='000000'), 'sub': PatternFill('solid', fgColor='DDEBF7')}
    fonts = {'ok': Font(bold=True, color='006100'), 'bad': Font(bold=True, color='9C0006'), 'warn': Font(bold=True)}

    def numfmt(v, unit):
        """Number format with the unit written after the number (the sheets have no unit column any more)."""
        if isinstance(v, float) and (abs(v - round(v)) > 1e-9 or unit in ('m/s', 'm/s²', 'm')):
            base = '0.0#' if abs(v) < 100 else '#,##0.0'
        else:
            base = '#,##0'
        return f'{base} "{unit}"' if unit else base

    def put(c, v, unit=None, align='right'):
        if isinstance(v, float) and numfmt(v, None) == '#,##0':
            v = round(v)
        num = isinstance(v, (int, float)) and not isinstance(v, bool)
        if isinstance(v, str) and unit and v not in ('—',) and not v.endswith(unit):
            v = f'{v} {unit}'
        c.value = v
        c.border = box
        c.alignment = Alignment(wrap_text=True, vertical='center', horizontal=align if num else 'center')
        if num:
            c.number_format = numfmt(v, unit)

    def heads(ws, row0, cols, sub):
        for col, (text, width) in cols.items():
            ws.column_dimensions[col].width = width
            for rr in (row0, row0 + 1):
                c = ws[f'{col}{rr}']
                c.fill, c.border, c.font = fills['head'], box, Font(bold=True)
                c.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
            ws[f'{col}{row0}'] = text
            if col not in sub:
                ws.merge_cells(f'{col}{row0}:{col}{row0 + 1}')
        first = min(sub)
        ws.merge_cells(f'{first}{row0}:{max(sub)}{row0}')
        for col, text in sub.items():
            ws[f'{col}{row0 + 1}'] = text

    def tone_cells(ws, rw, x, note_col, g_col):
        tone = x['tone']
        if tone in ('ok', 'bad', 'warn'):
            ws[f'{note_col}{rw}'].fill, ws[f'{note_col}{rw}'].font = fills[tone], fonts[tone]
            if x['g'] is not None:
                ws[f'{g_col}{rw}'].fill, ws[f'{g_col}{rw}'].font = fills[tone], Font(bold=True)
        elif tone == 'util' or x['g'] is not None:
            if tone == 'util':
                ws[f'{note_col}{rw}'].fill = fills['util']
            if x['g'] is not None:
                ws[f'{g_col}{rw}'].fill, ws[f'{g_col}{rw}'].font = fills['util_g'], Font(bold=True)

    def page(ws, freeze):
        ws.freeze_panes = freeze
        ws.page_setup.orientation = 'landscape'
        ws.sheet_properties.pageSetUpPr.fitToPage = True
        ws.page_setup.fitToWidth = 1
        ws.page_setup.fitToHeight = 0

    def area_util(key):
        units = [(k, u) for k, u in equip[key] if u is not None and k]
        total = sum(k for k, _ in units)
        return sum(k * u for k, u in units) / total if total else None

    # ---------------------------------------------------------------- sheet 1: Tong_Quan
    p1_ops = (rv.get('cong_nhan') or {}).get('P1', [])
    p1_people = len(p1_ops) * max(1, int(vc.get('p1_workers_per_station') or 1))
    work_s = sum(x['lam_viec'] / 100 * period for x in p1_ops) * max(1, int(vc.get('p1_workers_per_station') or 1))
    item_s = work_s / (boxes * n) if boxes else None
    summary = [('Chung (toàn hệ thống)', None, areas[0][1][0][1]),
               ('B. Khu vực Inbound', area_util('B'), [
                   req('Tần suất vận chuyển pallet lẻ loại 2', 120, 120, per_shift('sorting', 'pallet_het'), 'pallet / ca'),
                   req('Tần suất vận chuyển thùng carton lẻ loại 2', 3600, 3600, per_shift('sorting', 'thung_den_tang'), 'thùng / ca')]),
               ('C. Khu vực lưu trữ', area_util('C'), [
                   req('Tần suất nhập kho (pallet chẵn + pallet lẻ loại 1)', 280, 280, tg_k.get('nhap_cat', 0) / n, 'pallet / ca'),
                   req('Tần suất xuất kho', 400, 400, tg_k.get('xuat_ra_cong', 0) / n, 'pallet / ca')]),
               ('D. khu vực picking', area_util('D'), [x for x in areas[3][1][0][1] if x['c'] and x['c'].startswith(('Năng suất', 'Số order'))] + [
                   row('Thời gian picking 1 item', f=item_s, h='giây / hộp'),
                   row('Thời gian đi bộ của OP (thời gian làm việc không có ích)', 60, 10, walk_pct, h='% thời gian làm việc',
                       i=('Đạt' if walk_pct <= 10 else 'Chưa đạt') if walk_pct is not None else None,
                       tone=('ok' if walk_pct <= 10 else 'bad') if walk_pct is not None else None)])]
    ws.title = 'Tong_Quan'
    ws['A1'] = 'BÁO CÁO MÔ PHỎNG: CÔNG SUẤT HỆ THỐNG'
    ws['A1'].font = Font(bold=True, size=15)
    cols = {'A': ('Khu vực', 24), 'B': ('Hạng mục', 47.3), 'C': ('Yêu cầu KH', 26), 'D': ('Giải pháp', 26),
            'E': ('MÔ PHỎNG', 24), 'F': (None, 11.8), 'G': ('Đơn vị', 20.1), 'H': ('Đáp ứng / ghi chú', 47.6)}
    heads(ws, 3, cols, {'E': 'Công suất', 'F': 'Hiệu suất thiết bị'})
    rw = 5
    for area, util, rows in summary:
        a0 = rw
        for x in rows:
            ws[f'B{rw}'] = x['c']
            ws[f'B{rw}'].alignment = Alignment(wrap_text=True, vertical='center')
            for col in 'ABFGH':
                ws[f'{col}{rw}'].border = box
            put(ws[f'C{rw}'], x['d'], x['h'])
            put(ws[f'D{rw}'], x['e'], x['h'])
            put(ws[f'E{rw}'], x['f'], x['h'])
            ws[f'G{rw}'] = x['h']
            ws[f'G{rw}'].alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
            ws[f'H{rw}'] = x['i']
            ws[f'H{rw}'].alignment = Alignment(wrap_text=True, vertical='center')
            tone_cells(ws, rw, dict(x, g=None), 'H', 'F')
            rw += 1
        ws.merge_cells(f'A{a0}:A{rw - 1}')
        ws[f'A{a0}'] = area
        ws[f'A{a0}'].font = Font(bold=True)
        ws[f'A{a0}'].alignment = Alignment(vertical='top', wrap_text=True)
        if area.startswith(('B.', 'C.', 'D.')):
            ws.merge_cells(f'F{a0}:F{rw - 1}')
            g = ws[f'F{a0}']
            g.value, g.number_format, g.font = util, '0%', Font(bold=True)
            g.alignment = Alignment(horizontal='center', vertical='center')
            g.fill = fills['util_g']
        for col in cols:
            cc = ws[f'{col}{rw - 1}']
            cc.border = Border(left=thin, right=thin, top=thin, bottom=medium)
    page(ws, 'C5')

    # ---------------------------------------------------------------- detail sheets
    titles = {'B': 'KHU VỰC INBOUND', 'C': 'KHU VỰC LƯU TRỮ', 'D': 'KHU VỰC PICKING'}
    dcols = {'A': ('STT', 6.2), 'B': ('Tên thiết bị', 34), 'C': ('Hạng mục', 45.4), 'D': ('Yêu cầu KH', 15.1), 'E': ('Giải pháp', 16),
             'F': ('MÔ PHỎNG', 20), 'G': (None, 10), 'H': ('Đáp ứng / ghi chú', 47.6)}
    for sheet, (area, groups) in zip(DETAIL_SHEETS, areas[1:]):
        ds = ws.parent.create_sheet(sheet)
        ds['A1'] = f'BÁO CÁO MÔ PHỎNG: CÔNG SUẤT VÀ HIỆU SUẤT THIẾT BỊ {titles[area[:1]]}'
        ds['A1'].font = Font(bold=True, size=15)
        heads(ds, 3, dcols, {'F': 'Công suất', 'G': 'Hiệu suất'})
        ds.sheet_properties.outlinePr.summaryBelow = False      # + / - button on the visible head rows of each group
        rw, stt = 5, 0
        for name, rows in groups:
            shown = [x for x in rows if x['top']] or rows[:1]
            hidden = [x for x in rows if x not in shown]
            g0 = rw
            for x in shown + hidden:
                ds[f'C{rw}'] = x['c']
                ds[f'C{rw}'].alignment = Alignment(wrap_text=True, vertical='center')
                for col in 'ABC':
                    ds[f'{col}{rw}'].border = box
                put(ds[f'D{rw}'], x['d'], x['h'])
                put(ds[f'E{rw}'], x['e'], x['h'])
                put(ds[f'F{rw}'], x['f'], x['h'])
                gc = ds[f'G{rw}']
                gc.border = box
                if x['g'] is not None:
                    gc.value = x['g']
                    gc.number_format = '0.0%' if str(x['c']).startswith('% thời gian') else '0%'
                    gc.alignment = Alignment(horizontal='center', vertical='center')
                ds[f'H{rw}'] = x['i']
                ds[f'H{rw}'].border = box
                ds[f'H{rw}'].alignment = Alignment(wrap_text=True, vertical='center')
                tone_cells(ds, rw, x, 'H', 'G')
                if x['top'] and x['c'] and x['c'].startswith(('Công suất', 'Hiệu suất', 'Sức chứa', 'Tỉ lệ lấp đầy')):
                    ds[f'C{rw}'].font = Font(bold=True)
                need = max(text_lines(x['c'], dcols['C'][1]), text_lines(x['i'], dcols['H'][1]) if x['i'] else 1)
                ds.row_dimensions[rw].height = need * LINE_PT + 4 if need > 1 else None
                if x not in shown:
                    ds.row_dimensions[rw].outline_level = 1
                    ds.row_dimensions[rw].hidden = True
                rw += 1
            if not name.startswith('THÔNG TIN'):
                stt += 1
                ds[f'A{g0}'] = stt
            for col in 'AB':
                if rw - 1 > g0:
                    ds.merge_cells(f'{col}{g0}:{col}{rw - 1}')
                ds[f'{col}{g0}'].alignment = Alignment(horizontal='center' if col == 'A' else 'left', vertical='top', wrap_text=True)
            ds[f'B{g0}'] = name
            ds[f'B{g0}'].font = Font(bold=True)
            if text_lines(name, dcols['B'][1]) > len(shown):
                ds.row_dimensions[g0].height = (text_lines(name, dcols['B'][1]) - len(shown) + 1) * LINE_PT + 4
            for col in dcols:
                cc = ds[f'{col}{rw - 1}']
                cc.border = Border(left=cc.border.left, right=cc.border.right, top=cc.border.top, bottom=medium)
        page(ds, 'D5')

    # ---------------------------------------------------------------- workers per area
    ws_op = ws.parent.create_sheet('Số lượng OP từng khu vực')
    cn = rv.get('cong_nhan') or {}
    rd = mb.get('docking') or {}

    def people(kind, per_key):
        return len(cn.get(kind, [])) * max(1, int(vc.get(per_key) or 1)) if per_key else len(cn.get(kind, []))

    def busy_of(kind):
        return (mean([x['lam_viec'] for x in cn.get(kind, [])]) or 0) / 100 if cn.get(kind) else None

    dock_t = rd.get('tong') or {}
    forks = rk.get('xe_nang') or []
    ops = [('I', 'Inbound', [
               ('Công nhân dock (dỡ hàng xe tải)', rd.get('cong_nhan'), (dock_t.get('pallet_kho', 0) + dock_t.get('pallet_sorting', 0)) / n,
                'pallet / ca', (rd.get('cn_lam_viec_pct') or 0) / 100 if rd.get('cn_lam_viec_pct') is not None else None),
               ('Công nhân bốc thùng lên băng tải (trạm unpack pallet lẻ)', sorting_tb.get('cong_nhan', so.get('operator_count')),
                ((mb.get('sorting') or {}).get('tong') or {}).get('thung_len_bang', 0) / n, 'thùng / ca', ops_util)]),
           ('II', 'Lưu trữ', [
               ('Lái xe nâng (buffer nhập kho → băng tải)', len(forks), sum(a['chuyen'] for a in forks) / n, 'pallet / ca',
                (mean([a['lam_viec'] for a in forks]) or 0) / 100 if forks else None),
               ('Công nhân unpack box sau xuất kho (kéo pallet + hạ thùng)', people('Z05', None),
                sum(x.get('thung', 0) for x in cn.get('Z05', [])) / n, 'thùng / ca', busy_of('Z05')),
               ('Công nhân unpack box sau xuất kho (lấy hộp vào tote)', people('U2', 'u2_workers_per_station'),
                sum(per_floor.get(f, {}).get('u2_boc', 0) for f in floors) / n, 'thùng / ca', busy_of('U2'))]),
           ('III', 'Sorting & Picking', [
               ('Công nhân unpack box sau sorting', people('U1', 'u1_workers_per_station'),
                sum(per_floor.get(f, {}).get('u1_boc', 0) for f in floors) / n, 'thùng / ca', busy_of('U1')),
               ('OP picking (trạm goods-to-person)', p1_people, boxes, 'hộp / ca', busy_of('P1'))])]
    ws_op['A1'] = 'BẢNG SỐ LƯỢNG CÔNG NHÂN THAM GIA VẬN HÀNH HỆ THỐNG'
    ws_op['A1'].font = Font(bold=True, size=15)
    ocols = {'A': 'STT', 'B': 'Khu vực', 'C': 'Số lượng OP', 'D': 'Công suất', 'E': 'Hiệu suất'}
    for col, w in zip(ocols, (7, 58, 14, 22, 12)):
        ws_op.column_dimensions[col].width = w
        c = ws_op[f'{col}3']
        c.value, c.fill, c.border, c.font = ocols[col], fills['head'], box, Font(bold=True)
        c.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
    rw, total, total_w = 4, 0, 0.0
    for code, area_name, items in ops:
        head = rw
        rw += 1
        cnt_area, w_area = 0, 0.0
        for k, (label, cnt_, out, unit, u) in enumerate(items, 1):
            ws_op[f'A{rw}'], ws_op[f'B{rw}'] = k, label
            put(ws_op[f'C{rw}'], cnt_ or 0, 'người')
            put(ws_op[f'D{rw}'], out, unit)
            e = ws_op[f'E{rw}']
            e.value, e.number_format, e.border = u, '0%', box
            e.alignment = Alignment(horizontal='center', vertical='center')
            for col in 'AB':
                ws_op[f'{col}{rw}'].border = box
                ws_op[f'{col}{rw}'].alignment = Alignment(horizontal='center' if col == 'A' else 'left', vertical='center', wrap_text=True)
            if cnt_ and u is not None:
                cnt_area += cnt_
                w_area += cnt_ * u
            rw += 1
        ws_op[f'A{head}'], ws_op[f'B{head}'] = code, area_name
        put(ws_op[f'C{head}'], sum(x[1] or 0 for x in items), 'người')
        e = ws_op[f'E{head}']
        e.value, e.number_format = (w_area / cnt_area if cnt_area else None), '0%'
        for col in ocols:
            c = ws_op[f'{col}{head}']
            c.fill, c.font, c.border = fills['sub'], Font(bold=True), box
            if col in 'AE':
                c.alignment = Alignment(horizontal='center', vertical='center')
        total += sum(x[1] or 0 for x in items)
        total_w += w_area
    ws_op[f'B{rw}'] = 'TỔNG'
    put(ws_op[f'C{rw}'], total, 'người')
    e = ws_op[f'E{rw}']
    e.value, e.number_format = (total_w / total if total else None), '0%'
    for col in ocols:
        c = ws_op[f'{col}{rw}']
        c.font, c.border, c.fill = Font(bold=True), box, fills['head']
    e.alignment = Alignment(horizontal='center', vertical='center')
    ws_op[f'A{rw + 2}'] = ('Công suất: sản lượng của nhóm công nhân trong 1 ca. Hiệu suất: tỉ lệ thời gian làm việc sinh công hữu ích, '
                           'trung bình theo người (dòng khu vực và dòng tổng: trung bình theo số người).')
    ws_op[f'A{rw + 2}'].font = Font(italic=True, color='595959')
    ws_op.merge_cells(f'A{rw + 2}:E{rw + 2}')
    ws_op[f'A{rw + 2}'].alignment = Alignment(wrap_text=True, vertical='top')
    ws_op.row_dimensions[rw + 2].height = 2 * LINE_PT + 4
    page(ws_op, 'A4')


def _module_overview(ws, r, ratio):
    """Sheet Chi_Tieu: stage criteria of the integrated run, module verdicts and hand-overs (detail of sheet Tong_Quan)."""
    ws.title = 'Chi_Tieu'
    n, S = r['so_ngay'], r['ca_s']
    shift_h = S / 3600
    s = Sheet(ws, [30, 42, 16, 16, 14, 13, 14, 60])
    s.title('CHI TIẾT CHỈ TIÊU — KHI CHẠY TÍCH HỢP',
            f'Khu vực Inbound → Khu vực lưu trữ → Khu vực Sorting & Picking chạy trong 1 mô hình (controller.py), bàn giao thật giữa các khâu. '
            f'Chi tiết từng module: sheet M2–M4 (sheet Tong_Quan của báo cáo module, đo trong lần chạy tích hợp). Kỳ đánh giá: {n} ca × '
            f'{shift_h:g} giờ. Xuất lúc {r["thoi_diem_xuat"]}. Thời gian máy chạy: {r["wall_s"] / 60:.0f} phút.')
    verdicts = [(row, verdict(row, ratio)[0]) for row in r['cong_doan']]

    s.section('I. TÓM TẮT KẾT QUẢ', 8)
    s.note(f'ĐẠT = tồn cuối ca không tăng dần và đầu ra ≥ {ratio:.0%} kế hoạch (phần thiếu là hàng dở dang cuối kỳ). '
           f'{SHORT} = khâu theo kịp phần được giao nhưng khâu trước giao thiếu. "Chạy riêng" = module chạy độc lập, quy về {n} ca.')
    s.header(['Module', 'Chỉ tiêu', 'Kế hoạch', 'Thực tế', 'Đáp ứng', 'Chạy riêng', 'Tồn cuối kỳ', 'Đánh giá'])
    for row, v in verdicts:
        bl = row['ton_cuoi_ca']
        s.line([row['module'], row['chi_tieu'], row['ke_hoach'], row['dau_ra'], row['dau_ra'] / row['ke_hoach'] if row['ke_hoach'] else None,
                row.get('chay_rieng'), bl[-1] if bl and bl[-1] is not None else None, v],
               fmt={3: '#,##0', 4: '#,##0', 5: '0.0%', 6: '#,##0', 7: '#,##0'}, verdict_col=8)
    s.gap()

    s.section('II. KẾT LUẬN CHUNG', 8)
    bad = [row for row, v in verdicts if v == BAD]
    short = [row for row, v in verdicts if v == SHORT]
    ok = not bad and not short
    s.text(f"{'ĐẠT' if ok else 'KHÔNG ĐẠT'}: khi ghép 4 module, nhà máy {'xử lý kịp' if ok else 'chưa xử lý kịp'} kế hoạch mỗi ca.",
           bold=True, color='006100' if ok else '9C0006')
    for row in bad:
        s.text(f"Không đạt — {row['module']}: {row['chi_tieu']} ({row['dau_ra']:,} / {row['ke_hoach']:,.0f}).", color='9C0006')
    for row in short:
        s.text(f"Thiếu đầu vào — {row['module']}: {row['chi_tieu']} theo kịp phần được giao ({row['dau_vao']:,}); khâu trước giao thiếu.")
    busy = busiest(r)
    s.text('Nguồn lực bận nhất: ' + '; '.join(f"{x['ten']} ({x['module']}) làm việc {x['lam_viec']:.0f}%" for x in busy) + '.')
    tk = r['ton_kho']
    s.text(f"Tồn kho: {tk['dau']:,} → {tk['cuoi']:,} pallet sau {n} ca ({(tk['cuoi'] - tk['dau']) / n:+,.0f} pallet/ca); sức chứa kho "
           f"{format(tk['suc_chua'], ',') + ' pallet' if tk.get('suc_chua') else 'không giới hạn trong lần chạy này (suc_chua_kho_pallet)'}.")
    s.gap()

    s.section('III. CHI TIẾT TỪNG MODULE (SHEET TỔNG QUAN CỦA BÁO CÁO MODULE, ĐO TRONG MÔ PHỎNG TỔNG)', 8)
    s.note('Mỗi sheet M2–M4 là sheet Tong_Quan của báo cáo module chạy riêng (cùng bố cục, cùng tiêu chí ĐẠT, cùng code), '
           'nhưng số liệu lấy từ lần chạy tích hợp này: đầu vào của module là đầu ra thật của module trước.')
    s.header(['Module', 'Sheet', 'Chỉ tiêu ĐẠT', 'Không đạt', 'Tham khảo', '', '', 'Ghi chú'])
    for sheet, key, title in MODULE_SHEETS:
        counts = _module_counts(key, (r.get('module_bao_cao') or {}).get(key))
        if counts is None:
            s.line([title, sheet, None, None, None, '', '', 'Chưa có số liệu (kết quả của bản chạy cũ): chạy lại run_tong_hop.py'])
            continue
        good, bad_n, info = counts
        s.line([title, sheet, good, bad_n, info, '', '', 'ĐẠT' if not bad_n else 'KHÔNG ĐẠT: xem mục B của sheet'],
               fmt={3: '#,##0', 4: '#,##0', 5: '#,##0'})
    s.gap()

    b = r['ban_giao']
    s.section('IV. BÀN GIAO GIỮA CÁC MODULE (ĐO THỰC TRONG MÔ PHỎNG TỔNG)', 8)
    s.header(['Từ → tới', 'Đại lượng', 'TB', 'P95', 'Lớn nhất', 'Lượt', '', 'Khi chạy riêng module giả định'])
    staged = b['dock_cho_o_buffer_s'].get('staged') or {'tb': 0, 'p95': 0, 'max': 0, 'n': 0}
    for name, how, st, unit, assume in [
            ('Buffer nhập kho → Kho', 'Pallet nằm ở buffer chờ xe nâng nhấc', b['buffer_cho_xe_nang_phut'], 'min', 'Module 2: pallet đến đều'),
            ('Kho → Vận chuyển', f'Cổng xuất tầng chờ {TK.U2.lower()} kéo pallet', b['cong_cho_z05_keo_s'], 's', 'Module 2: 40 giây'),
            ('Vận chuyển → Kho', 'Pallet hoàn: đưa về → cất xong vào kệ', b['hoan_bat_dau_den_cat_phut'], 'min', 'Module 2: đo riêng phần kho'),
            ('Sorting → Vận chuyển', 'Thùng chạy băng: lên băng → đầu nhánh', b['bang_tai_s'], 's', 'Module 3 và 4 tách tại đầu nhánh'),
            ('Sorting → Vận chuyển', f'Thùng chờ ở đầu nhánh tới khi công nhân {TK.U1.lower()} mở', b['thung_cho_u1_phut'], 'min',
             'Module 3: công nhân nhận ngay'),
            ('Kho → Vận chuyển', 'Lệnh xuất → pallet ra cổng tầng', b['lenh_den_cong_phut'], 'min', 'Module 4: pallet lên cổng khi có chỗ')]:
        conv = (lambda v: hms(v / 60)) if unit == 's' else hms
        s.line([name, how, conv(st['tb']), conv(st['p95']), conv(st['max']), st['n'], '', assume], fmt={6: '#,##0'})
    ws.freeze_panes = 'A4'


def _overview(ws, r, ratio):
    ws.title = 'Cong_Doan'
    n, kh = r['so_ngay'], r['ke_hoach']
    s = Sheet(ws, [16, 38, 13, 13, 13, 13, 12, 14, 15, 44])
    s.title('BÁO CÁO MÔ PHỎNG TỔNG — 4 MODULE CHẠY CÙNG NHAU',
            f'Khu vực Inbound → Khu vực lưu trữ → Khu vực Sorting & Picking chạy trong 1 mô hình (controller.py), bàn giao thật giữa các khâu. '
            f'Kỳ đánh giá: {n} ca × {r["ca_s"] / 3600:g} giờ. Xuất lúc {r["thoi_diem_xuat"]}. Thời gian máy chạy: {r["wall_s"] / 60:.0f} phút.'
            + (f' XEM 3D DỪNG SỚM ở {r["ky_danh_gia_s"] / 3600:.2f} giờ mô phỏng: kế hoạch = kế hoạch ca × phần đã chạy.'
               if r.get('dung_som') else ''))

    s.section('A. KẾ HOẠCH MỖI CA (TỪ 4 FILE CẤU HÌNH MODULE)', 10)
    s.header(['Khâu', 'Nội dung', 'Mỗi ca', 'Đơn vị', 'Nguồn'])
    for row in [('Kho tự động', f"Pallet tới buffer nhập kho (chẵn{' + lẻ loại 1' if kh['gt10_di_kho'] else ''})", kh['pallet_kho'], 'pallet', 'docking_config.json'),
                ('Sorting', 'Pallet lẻ loại 2 tới vị trí cấp băng', kh['pallet_sorting'], 'pallet', 'docking_config.json'),
                ('Kho tự động', 'Lệnh xuất (bóc hết + xuất tạm), đều, dừng sớm trước khi hết ca', kh['lenh_xuat'], 'lệnh', 'kho_config.json'),
                ('Sorting', 'Thùng lẻ lên băng', kh['thung_le'], 'thùng', 'kế hoạch xe tải'),
                ('Vận chuyển', f'Thùng pallet kho vào {TK.KHU_U2.lower()}', kh['thung_u2'], 'thùng', 'kho_config.json'),
                ('Vận chuyển', f'Nhu cầu {TK.KHU_P1.lower()}', kh['p1'] or 'liên tục', 'thùng', 'van_chuyen_config.json')]:
        s.line(row, fmt={3: '#,##0'})
    s.gap()

    s.section('B. KẾT QUẢ TỪNG KHÂU TRONG MÔ PHỎNG TỔNG', 10)
    s.note(f'ĐẠT = tồn cuối ca không tăng dần và đầu ra ≥ {ratio:.0%} kế hoạch (phần thiếu là hàng dở dang cuối kỳ). '
           f'{SHORT} = khâu theo kịp đầu vào nhưng khâu trước giao thiếu. "Chạy riêng" = kết quả khi chạy module độc lập, quy về {n} ca.')
    s.header(['Module', 'Chỉ tiêu', 'Kế hoạch', 'Đầu vào thực', 'Đầu ra thực', 'Chạy riêng', 'Đáp ứng', 'Tồn cuối kỳ',
              'Đánh giá', 'Ghi chú'])
    verdicts = []
    for row in r['cong_doan']:
        v, keeps = verdict(row, ratio)
        verdicts.append((row, v))
        bl = row['ton_cuoi_ca']
        note = ''
        if bl and bl[0] is not None:
            ok, growth, tol = trend_ok(bl, row.get('ke_hoach_ca'))
            note = (f"Tồn cuối ca {min(bl[1:] or bl):,}–{max(bl[1:] or bl):,}; xu hướng {growth:+,.0f} cả kỳ "
                    f"(cho phép ±{tol:,.0f}){'' if ok else ' → TĂNG DẦN'}")
        if row.get('ke_hoach_goc'):
            note += (f". Kế hoạch tính theo số thùng thực trên pallet đã kéo (nếu mọi pallet đủ thùng: {row['ke_hoach_goc']:,.0f}; "
                     'pallet xuất tạm xuất lại chỉ còn thùng dư)')
        s.line([row['module'], row['chi_tieu'], row['ke_hoach'], row['dau_vao'], row['dau_ra'], row['chay_rieng'],
                row['dau_ra'] / row['ke_hoach'] if row['ke_hoach'] else None, bl[-1] if bl and bl[-1] is not None else None, v, note],
               fmt={3: '#,##0', 4: '#,##0', 5: '#,##0', 6: '#,##0', 7: '0.0%', 8: '#,##0'}, verdict_col=9)
    s.gap()

    b = r['ban_giao']
    s.section('C. BÀN GIAO GIỮA CÁC MODULE (ĐO THỰC TRONG MÔ PHỎNG TỔNG)', 10)
    s.header(['Từ → tới', 'Đại lượng', 'TB', 'P95', 'Lớn nhất', 'Lượt', '', '', '', 'Khi chạy riêng module giả định'])
    sw = b['dock_cho_o_buffer_s']
    staged = sw.get('staged') or {'tb': 0, 'p95': 0, 'max': 0, 'n': 0}
    for name, how, st, unit, assume in [
            ('Buffer nhập kho → Kho', 'Pallet nằm ở buffer chờ xe nâng nhấc', b['buffer_cho_xe_nang_phut'], 'min', 'Module 2: pallet đến đều, buffer không đầy'),
            ('Kho → Vận chuyển', f'Cổng xuất tầng chờ {TK.U2.lower()} kéo pallet', b['cong_cho_z05_keo_s'], 's', 'Module 2: 40 giây'),
            ('Vận chuyển', f'{TK.U2} — xuất tạm: bắt đầu hạ thùng → đưa pallet dư về', b['xuat_tam_boc_den_hoan_s'], 's', 'Module 2: 600 giây'),
            ('Vận chuyển → Kho', 'Pallet hoàn: bắt đầu đưa về → cất xong vào kệ', b['hoan_bat_dau_den_cat_phut'], 'min', 'Module 2: đo riêng phần kho'),
            ('Sorting → Vận chuyển', 'Thùng chạy băng: lên băng → đầu nhánh', b['bang_tai_s'], 's', 'Module 3 và 4 tách tại đầu nhánh'),
            ('Sorting → Vận chuyển', f'Thùng chờ ở đầu nhánh tới khi công nhân {TK.U1.lower()} mở', b['thung_cho_u1_phut'], 'min',
             'Module 3: công nhân nhận ngay'),
            ('Kho → Vận chuyển', 'Lệnh xuất → pallet ra cổng tầng', b['lenh_den_cong_phut'], 'min', 'Module 4: pallet lên cổng khi có chỗ')]:
        conv = (lambda v: hms(v / 60)) if unit == 's' else hms
        s.line([name, how, conv(st['tb']), conv(st['p95']), conv(st['max']), st['n'], '', '', '', assume], fmt={6: '#,##0'})
    s.line(['Vận chuyển', 'Chu trình nhập kho: buffer → cất xong', hms(b['nhap_buffer_den_cat_phut']['tb']), hms(b['nhap_buffer_den_cat_phut']['p95']),
            hms(b['nhap_buffer_den_cat_phut']['max']), b['nhap_buffer_den_cat_phut']['n'], '', '', '', 'Module 2 chạy riêng: TB 4:12'], fmt={6: '#,##0'})
    s.gap()

    s.section('D. KẾT LUẬN', 10)
    bad = [row for row, v in verdicts if v == BAD]
    short = [row for row, v in verdicts if v == SHORT]
    ok = not bad and not short
    s.text(f"{'ĐẠT' if ok else 'KHÔNG ĐẠT'}: khi ghép 4 module, nhà máy {'xử lý kịp' if ok else 'chưa xử lý kịp'} kế hoạch mỗi ca.",
           bold=True, color='006100' if ok else '9C0006')
    for row in bad:
        s.text(f"Không đạt — {row['module']}: {row['chi_tieu']} ({row['dau_ra']:,} / {row['ke_hoach']:,.0f}).", color='9C0006')
    for row in short:
        why = 'khâu trước giao thiếu'
        s.text(f"Thiếu đầu vào — {row['module']}: {row['chi_tieu']} theo kịp phần được giao ({row['dau_vao']:,}); {why}.")
    busy = busiest(r)
    s.text('Nguồn lực bận nhất: ' + '; '.join(f"{x['ten']} ({x['module']}) làm việc {x['lam_viec']:.0f}%" for x in busy) + '.')
    diff = [row for row in r['cong_doan'] if row['chay_rieng'] and row['dau_ra'] < 0.98 * row['chay_rieng']]
    if r.get('co_so_gp'):
        s.text('Chỉ đánh giá mô phỏng tổng; không sử dụng kết quả chạy riêng để so sánh hoặc kết luận.')
    elif diff:
        s.text('Giảm so với chạy riêng: ' + '; '.join(f"{row['chi_tieu']} {row['dau_ra']:,} so với {row['chay_rieng']:,.0f}" for row in diff)
               + ' — ảnh hưởng của việc ghép (bàn giao thật, dùng chung lối đi / thang / cổng).')
    else:
        s.text('Không khâu nào giảm quá 2% so với khi chạy riêng: các giả định bàn giao của từng module là phù hợp.')
    s.text(f"Tồn kho: {r['ton_kho']['dau']:,} → {r['ton_kho']['cuoi']:,} pallet sau {n} ca.")
    ws.freeze_panes = 'A4'


def _days(ws, r):
    rows = r['cong_doan']
    n = r['so_ngay']
    s = Sheet(ws, [44] + [10] * n)
    s.title('THEO NGÀY', 'Phần 1: đầu ra từng ca. Phần 2: tồn cuối ca (đã vào khâu nhưng chưa xong) — tăng dần nghĩa là khâu không theo kịp.')
    s.section('1. ĐẦU RA TỪNG CA', n + 1)
    s.header(['Chỉ tiêu'] + [f'Ngày {d + 1}' for d in range(n)])
    first = s.row
    for row in rows:
        s.line([f"{row['module']}: {row['chi_tieu']}"] + row['ra_theo_ngay'], fmt={k: '#,##0' for k in range(2, n + 2)})
    s.gap()
    s.section('2. TỒN CUỐI CA', n + 1)
    s.header(['Chỉ tiêu'] + [f'Ngày {d + 1}' for d in range(n)])
    for row in rows:
        if row['ton_cuoi_ca'] and row['ton_cuoi_ca'][0] is not None:
            s.line([f"{row['module']}: {row['chi_tieu']}"] + row['ton_cuoi_ca'], fmt={k: '#,##0' for k in range(2, n + 2)})
    ch = BarChart()
    ch.title = 'Pallet: cất kho, ra cổng tầng, kéo vào khu unpack (mỗi ca)'
    keys = [tuple(x.get('chay_rieng_khoa') or ()) for x in rows]
    for i in [keys.index(k) for k in (('kho_tu_dong', 'nhap_cat'), ('kho_tu_dong', 'xuat_ra_cong'), ('van_chuyen', 'z05_keo'))
              if k in keys]:
        ch.add_data(Reference(ws, min_col=1, max_col=n + 1, min_row=first + i, max_row=first + i), from_rows=True, titles_from_data=True)
    ch.set_categories(Reference(ws, min_col=2, max_col=n + 1, min_row=first - 1))
    ch.height, ch.width = 9, 22
    ws.add_chart(ch, f'B{s.row + 2}')


def _resources(ws, r):
    s = Sheet(ws, [16, 56, 11, 13, 13, 13, 13, 13])
    s.title('HIỆU SUẤT NGUỒN LỰC TRONG MÔ PHỎNG TỔNG', 'Làm việc + Chờ + Sạc + Rảnh = 100% thời gian kỳ. Chờ = có việc nhưng phải đợi nguồn lực khác. '
            'Hiệu suất = Làm việc + Chờ. AGV: Làm việc = chạy; Chờ = chờ đường + chờ trong nhiệm vụ + chờ pick tại trạm; '
            'Rảnh = không có nhiệm vụ, đứng chơi. '
            f'{TK.CN_U2}: dòng gộp là trung bình theo số người của 2 việc bên dưới.')
    s.header(['Module', 'Nguồn lực', 'Số lượng', 'Làm việc', 'Chờ', 'Sạc', 'Rảnh', 'Hiệu suất'])
    for x in r['nguon_luc']:
        name = f"   · {x['ten'].split(' — ', 1)[1]}" if x['ten'] in (TK.CN_Z05, TK.CN_U2_LO) else x['ten']
        cho, sac = x['cho'], x.get('sac', 0.0)
        if sac and abs(cho - sac) < 1e-9:   # pallet_agv.resource() reports its charging time as 'cho' and 'sac'
            cho = 0.0
        s.line([x['module'], name, x['so_luong'], x['lam_viec'] / 100, cho / 100, sac / 100, x['ranh'] / 100,
                (x['lam_viec'] + cho) / 100], fmt={4: '0.0%', 5: '0.0%', 6: '0.0%', 7: '0.0%', 8: '0.0%'})
    s.gap()
    s.section('Lộ tuyến AGV (chuyến cả kỳ)', 6)
    s.header(['Mã', 'Lộ tuyến', 'Chuyến', 'Chuyến / ca'])
    names = {'UNP-U1T': f'a+b — trolley {TK.U1.lower()}', 'UNP-U2T': f'a+b — trolley {TK.U2.lower()}',
             'UNP-U1R': f'c+d — rack {TK.U1.lower()}', 'UNP-U2R': f'c+d — rack {TK.U2.lower()}',
             'PK-P1R': f'e — rack hàng ra {TK.P1.lower()}', 'PK-P1T': f'f — trolley thùng rỗng ra {TK.P1.lower()}',
             'PK-P1V': f'e — rack hàng ra {TK.P1.lower()}, AGV chờ dưới gầm khi pick, rack về ô cũ'}
    for code, cnt in r['lo_tuyen_agv'].items():
        s.line([code, names.get(code, code), cnt, cnt / r['so_ngay']], fmt={3: '#,##0', 4: '#,##0.0'})
    gt = r['giao_thong_agv']
    s.text(f"Giao thông AGV khu 4 tầng: {gt.get('trips', 0):,} lượt chạy, chờ đường TB {gt.get('wait_s', 0) / max(1, gt.get('trips', 1)):.1f} giây/lượt, "
           f"lớn nhất {gt.get('max_wait_s', 0):.0f} giây.")


CONFIG_FILES = {'docking': 'docking/docking_config.json', 'kho': 'kho_tu_dong/kho_config.json',
                'sorting': 'sorting/sorting_config.json', 'van_chuyen': 'van_chuyen/van_chuyen_config.json'}


def _notes(mod):
    """_ghi_chu of a module config (meaning of each key), {} when unreadable."""
    try:
        path = Path(__file__).resolve().parents[1] / CONFIG_FILES[mod]
        return json.loads(path.read_text(encoding='utf-8')).get('_ghi_chu') or {}
    except (KeyError, OSError, ValueError):
        return {}


def _inputs(ws, r):
    s = Sheet(ws, [16, 34, 22, 100])
    s.title('THÔNG SỐ ĐÃ DÙNG', 'Lấy từ 4 file cấu hình module (giá trị của lần chạy này). Ý nghĩa lấy từ ghi chú trong file cấu hình. '
            'Số người / thiết bị thực tế của lần chạy: sheet Nguon_Luc.')
    s.header(['Module', 'Khoá', 'Giá trị', 'Ý nghĩa'])
    for mod, cfg in r['tham_so']['module'].items():
        notes = _notes(mod)
        for k, v in cfg.items():
            s.line([mod, k, str(v), TK.doi_chu(str(notes.get(k, '')))])


def _assumptions(ws, r=None):
    s = Sheet(ws, [118])
    s.title('GIẢ ĐỊNH, GIỚI HẠN VÀ CÁCH ĐỌC', 'Quy tắc đầy đủ: modules/tong_hop/QUY_TAC_TONG_HOP.md')
    if (r or {}).get('co_so_gp'):
        s.para('Lần đánh giá này chỉ xét mô phỏng tổng. Các cột Chạy riêng để trống; không đọc kết quả chạy riêng. '
               'Khu unpack dùng 1 AGV Forklift và 1 trụ sạc/tầng, công nhân không kéo pallet. '
               'Pin AGV unpack giả định tiêu hao tuyến tính theo thời gian chuyển động; thời gian sạc ghi trong kết quả. '
               'Một ca chưa đủ để đánh giá xu hướng tồn kho qua nhiều ngày. Chưa mô phỏng đầy đủ SKU, hạn dùng FEFO và đơn hàng Pick to light.')
    for t in [
        'Mô phỏng tổng chạy controller.main của mô hình toàn nhà máy: không có điểm bàn giao giả lập — pallet nhập kho đến buffer theo kế hoạch xe tải (phần dock chỉ là nguồn cấp, không đánh giá), '
        f'xe nâng kho lấy đi; kho đưa pallet thật ra cổng tầng, {TK.KHU_U2.lower()} kéo đi; pallet hoàn đi ngược thang xuất về kệ; '
        f'thùng lẻ đi băng tải tới {TK.KHU_U1.lower()}.',
        f'Tên khu: {TK.KHU_U1}; {TK.KHU_U2} (gộp 1 khu, công nhân gộp chung: {TK.VIEC_KEO} / {TK.VIEC_LO}); {TK.KHU_P1}.',
        'Thông số lấy từ 4 file cấu hình module (một nguồn duy nhất). Các quyết định khi làm module đã nằm trong code dùng chung: pallet lẻ >10 '
        f'đi kho, phân công công nhân dock theo thứ tự đến, lệnh xuất đều trong ca, nhu cầu {TK.KHU_P1.lower()}.',
        'Chạy nhanh với bước 0,25 giây (chu kỳ công nhân tính theo thời gian như Module 3, 4); Module 2 chạy riêng dùng 0,1 giây.',
        'Số người / thiết bị đặt được trong file cấu hình module, trong giới hạn bản vẽ (modules/bo_tri.py): AGV mỗi tầng, công nhân '
        f'{TK.VIEC_KEO} và vị trí bóc pallet, số người / trạm của ba khu 4 tầng, vị trí cấp băng và công nhân sorting. Ô buffer dock, '
        'shuttle, thang, xe nâng kho theo CAD (even/odd_buffer_count của Docking chỉ dùng khi chạy riêng). Tồn kho đầu kỳ theo kho_config.json.',
        ('Không so sánh chạy riêng trong lần đánh giá này.' if (r or {}).get('co_so_gp') else
         'Cột "Chạy riêng" lấy từ reports/<module>/ket_qua_*.json (lần chạy riêng gần nhất), quy về cùng số ca.'),
        'Đầu vào kế hoạch rải đều, đơn cuối ca đến sớm theo last_order_before_end_s của từng module; không mô phỏng sự cố thiết bị, nghỉ giữa ca.',
    ]:
        s.para(t)
