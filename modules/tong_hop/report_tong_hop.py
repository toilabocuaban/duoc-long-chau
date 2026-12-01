"""Excel report of the mô phỏng tổng: every module measured inside the one integrated run, compared with its standalone
result, plus the measured hand-overs between modules."""
import json
import sys
from datetime import datetime
from pathlib import Path

from openpyxl import Workbook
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
    _module_overview(wb.active, r, ratio)
    for sheet, key, _title in MODULE_SHEETS:
        _module_sheet(wb.create_sheet(sheet), key, (r.get('module_bao_cao') or {}).get(key), r)
    _overview(wb.create_sheet('Cong_Doan'), r, ratio)
    _days(wb.create_sheet('Theo_Ngay'), r)
    _resources(wb.create_sheet('Nguon_Luc'), r)
    _inputs(wb.create_sheet('Thong_So'), r)
    _assumptions(wb.create_sheet('Gia_Dinh_Gioi_Han'))
    path = out_dir / f"Bao_Cao_Tong_Hop_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
    save_workbook(wb, path)
    try:
        save_workbook(wb, out_dir / 'Bao_Cao_Tong_Hop_Moi_Nhat.xlsx')
    except PermissionError:
        print('Cảnh báo: Bao_Cao_Tong_Hop_Moi_Nhat.xlsx đang mở trong Excel nên chưa cập nhật; xem file có dấu thời gian.', flush=True)
    return path


# Overview sheet of every module report (report_<module>._overview), drawn from the module result measured inside the
# integrated run (module_views.py): same layout, same criteria, same code as when the module runs on its own.
MODULE_SHEETS = [('M1_Docking', 'docking', 'Module 1 — Docking'), ('M2_Kho_Tu_Dong', 'kho', 'Module 2 — Kho tự động'),
                 ('M3_Sorting', 'sorting', 'Module 3 — Sorting'), ('M4_Van_Chuyen', 'van_chuyen', 'Module 4 — Vận chuyển khu 4 tầng')]
INTEGRATED = ('Mô phỏng tổng: module trước và sau chạy thật trong cùng mô hình, đầu vào của module là đầu ra đo được của '
              'module trước (không dùng giả định bàn giao). Thời gian bàn giao đo thực: sheet Tong_Quan, mục IV.')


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


def _module_overview(ws, r, ratio):
    """Sheet 1: results of the integrated run; the overview of each module report follows in sheets M1..M4."""
    ws.title = 'Tong_Quan'
    n, S = r['so_ngay'], r['ca_s']
    shift_h = S / 3600
    s = Sheet(ws, [30, 42, 16, 16, 14, 13, 14, 60])
    s.title('BÁO CÁO MÔ PHỎNG TỔNG — TỔNG HỢP 4 MODULE KHI CHẠY TÍCH HỢP',
            f'Docking → Kho tự động → Sorting → Vận chuyển khu 4 tầng chạy trong 1 mô hình (controller.py), bàn giao thật giữa các khâu. '
            f'Chi tiết từng module: sheet M1–M4 (sheet Tong_Quan của báo cáo module, đo trong lần chạy tích hợp). Kỳ đánh giá: {n} ca × '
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
    s.note('Mỗi sheet M1–M4 là sheet Tong_Quan của báo cáo module chạy riêng (cùng bố cục, cùng tiêu chí ĐẠT, cùng code), '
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
            ('Docking → Kho / Sorting', 'Dock chờ ô buffer trống', staged, 's', 'Module 1: khâu sau lấy pallet ngay'),
            ('Docking ↔ Kho', 'Xe nâng tay dock chờ lối đi chung với xe nâng kho', b['dock_cho_loi_di_s'], 's', 'Module 1 chưa có xe nâng kho cắt ngang'),
            ('Docking → Kho', 'Pallet nằm ở buffer chờ xe nâng nhấc', b['buffer_cho_xe_nang_phut'], 'min', 'Module 2: pallet đến đều'),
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
            f'Docking → Kho tự động → Sorting → Vận chuyển khu 4 tầng chạy trong 1 mô hình (controller.py), bàn giao thật giữa các khâu. '
            f'Kỳ đánh giá: {n} ca × {r["ca_s"] / 3600:g} giờ. Xuất lúc {r["thoi_diem_xuat"]}. Thời gian máy chạy: {r["wall_s"] / 60:.0f} phút.')

    s.section('A. KẾ HOẠCH MỖI CA (TỪ 4 FILE CẤU HÌNH MODULE)', 10)
    s.header(['Khâu', 'Nội dung', 'Mỗi ca', 'Đơn vị', 'Nguồn'])
    for row in [('Docking', 'Xe tải đến (đều, dừng sớm trước khi hết ca)', kh['xe'], 'xe', 'docking_config.json'),
                ('Docking', f"Pallet tới buffer kho (chẵn{' + lẻ >10' if kh['gt10_di_kho'] else ''})", kh['pallet_kho'], 'pallet', 'docking_config.json'),
                ('Docking', 'Pallet lẻ tới cấp băng sorting', kh['pallet_sorting'], 'pallet', 'docking_config.json'),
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
            ('Docking → Kho / Sorting', 'Dock chờ ô buffer trống (pallet xong nhưng 8 ô đầy)', staged, 's', 'Module 1: khâu sau lấy pallet ngay (0 giây)'),
            ('Docking ↔ Kho', 'Xe nâng tay dock chờ lối đi chung với xe nâng kho', b['dock_cho_loi_di_s'], 's', 'Module 1 chưa có xe nâng kho cắt ngang'),
            ('Docking → Kho', 'Pallet nằm ở buffer chờ xe nâng nhấc', b['buffer_cho_xe_nang_phut'], 'min', 'Module 2: pallet đến đều, buffer không đầy'),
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
    if diff:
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
    ch.title = 'Pallet: tới buffer kho, cất kho, ra cổng tầng, kéo vào khu bóc thùng (mỗi ca)'
    for i in (1, 3, 4, 9):
        ch.add_data(Reference(ws, min_col=1, max_col=n + 1, min_row=first + i, max_row=first + i), from_rows=True, titles_from_data=True)
    ch.set_categories(Reference(ws, min_col=2, max_col=n + 1, min_row=first - 1))
    ch.height, ch.width = 9, 22
    ws.add_chart(ch, f'B{s.row + 2}')


def _resources(ws, r):
    s = Sheet(ws, [16, 56, 11, 13, 13, 13])
    s.title('HIỆU SUẤT NGUỒN LỰC TRONG MÔ PHỎNG TỔNG', 'Làm việc + Chờ + Rảnh = 100% thời gian kỳ. Chờ = có việc nhưng phải đợi nguồn lực khác. '
            f'{TK.CN_U2}: dòng gộp là trung bình theo số người của 2 việc bên dưới.')
    s.header(['Module', 'Nguồn lực', 'Số lượng', 'Làm việc', 'Chờ', 'Rảnh'])
    for x in r['nguon_luc']:
        name = f"   · {x['ten'].split(' — ', 1)[1]}" if x['ten'] in (TK.CN_Z05, TK.CN_U2_LO) else x['ten']
        s.line([x['module'], name, x['so_luong'], x['lam_viec'] / 100, x['cho'] / 100, x['ranh'] / 100], fmt={4: '0.0%', 5: '0.0%', 6: '0.0%'})
    s.gap()
    s.section('Lộ tuyến AGV (chuyến cả kỳ)', 6)
    s.header(['Mã', 'Lộ tuyến', 'Chuyến', 'Chuyến / ca'])
    names = {'UNP-U1T': f'a+b — trolley {TK.U1.lower()}', 'UNP-U2T': f'a+b — trolley {TK.U2.lower()}',
             'UNP-U1R': f'c+d — rack {TK.U1.lower()}', 'UNP-U2R': f'c+d — rack {TK.U2.lower()}',
             'PK-P1R': f'e — rack hàng ra {TK.P1.lower()}', 'PK-P1T': f'f — trolley thùng rỗng ra {TK.P1.lower()}'}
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


def _assumptions(ws):
    s = Sheet(ws, [118])
    s.title('GIẢ ĐỊNH, GIỚI HẠN VÀ CÁCH ĐỌC', 'Quy tắc đầy đủ: modules/tong_hop/QUY_TAC_TONG_HOP.md')
    for t in [
        'Mô phỏng tổng chạy controller.main của mô hình toàn nhà máy: không có điểm bàn giao giả lập — Docking giao pallet thật vào buffer, '
        f'xe nâng kho lấy đi; kho đưa pallet thật ra cổng tầng, {TK.KHU_U2.lower()} kéo đi; pallet hoàn đi ngược thang xuất về kệ; '
        f'thùng lẻ đi băng tải tới {TK.KHU_U1.lower()}.',
        f'Tên khu: {TK.KHU_U1} (mã trong code U1); {TK.KHU_U2} (gộp Zone 05 + U2, công nhân gộp chung: {TK.VIEC_KEO} / {TK.VIEC_LO}); '
        f'{TK.KHU_P1} (mã trong code P1).',
        'Thông số lấy từ 4 file cấu hình module (một nguồn duy nhất). Các quyết định khi làm module đã nằm trong code dùng chung: pallet lẻ >10 '
        f'đi kho, phân công công nhân dock theo thứ tự đến, lệnh xuất đều trong ca, nhu cầu {TK.KHU_P1.lower()}.',
        'Chạy nhanh với bước 0,25 giây (chu kỳ công nhân tính theo thời gian như Module 3, 4); Module 2 chạy riêng dùng 0,1 giây.',
        'Số người / thiết bị đặt được trong file cấu hình module, trong giới hạn bản vẽ (modules/bo_tri.py): AGV mỗi tầng, công nhân '
        f'{TK.VIEC_KEO} và vị trí bóc pallet, số người / trạm của ba khu 4 tầng, vị trí cấp băng và công nhân sorting. Ô buffer dock, '
        'shuttle, thang, xe nâng kho theo CAD (even/odd_buffer_count của Docking chỉ dùng khi chạy riêng). Tồn kho đầu kỳ theo kho_config.json.',
        'Cột "Chạy riêng" lấy từ reports/<module>/ket_qua_*.json (lần chạy riêng gần nhất), quy về cùng số ca.',
        'Đầu vào kế hoạch rải đều, đơn cuối ca đến sớm theo last_order_before_end_s của từng module; không mô phỏng sự cố thiết bị, nghỉ giữa ca.',
    ]:
        s.para(t)
