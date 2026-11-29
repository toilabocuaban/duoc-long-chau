"""Excel report of the mô phỏng tổng: every module measured inside the one integrated run, compared with its standalone
result, plus the measured hand-overs between modules."""
import sys
from datetime import datetime
from pathlib import Path

from openpyxl import Workbook
from openpyxl.chart import BarChart, Reference

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from report_common import BAD, INFO, OK, Sheet, hms  # noqa: E402

SHORT = 'THIẾU ĐẦU VÀO'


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


def add_standalone(r):
    """'Chạy riêng' column: the latest standalone result of each module (reports/<module>/ket_qua_*.json), scaled to
    the same number of shifts. Read when the report is written, so re-running a module and --report-only refreshes it."""
    reports = Path(__file__).resolve().parents[2] / 'reports'
    cache = {}
    by_name = {'Xe tải được giải phóng': ('docking', 'xe'), 'Pallet tới buffer nhập kho': ('docking', 'pallet_kho'),
               'Pallet lẻ tới vị trí cấp băng sorting': ('docking', 'pallet_sorting'), 'Nhập kho: pallet cất vào kệ': ('kho_tu_dong', 'nhap_cat'),
               'Xuất kho: pallet ra cổng tầng': ('kho_tu_dong', 'xuat_ra_cong'), 'Hoàn kho: pallet cất lại kệ': ('kho_tu_dong', 'hoan_cat'),
               'Pallet lẻ bốc hết lên băng': ('sorting', 'pallet_het'), 'Thùng lẻ tới đầu nhánh 4 tầng': ('sorting', 'thung_den_tang'),
               'U1: thùng bóc vào tote': ('van_chuyen', 'u1_boc'), 'Zone 05: pallet kéo khỏi cổng': ('van_chuyen', 'z05_keo'),
               'U2: thùng bóc vào tote': ('van_chuyen', 'u2_boc'), 'P1: thùng đóng gói': ('van_chuyen', 'p1_dong_goi')}
    for row in r['cong_doan']:
        mod, key = row.get('chay_rieng_khoa') or by_name.get(row['chi_tieu'], (None, None))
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
    add_standalone(r)
    # U2 plan in cartons: a partial pallet that went back to the rack holds only its leftover cartons when it is
    # dispatched again, which happens only when the modules run together. Count the plan with the cartons really on
    # the pallets Zone 05 pulled, scaled to the planned number of pallets.
    z05 = next((x for x in r['cong_doan'] if x['chi_tieu'].startswith('Zone 05')), None)
    u2 = next((x for x in r['cong_doan'] if x['chi_tieu'].startswith('U2')), None)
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
    _overview(wb.active, r, ratio)
    _days(wb.create_sheet('Theo_Ngay'), r)
    _resources(wb.create_sheet('Nguon_Luc'), r)
    _inputs(wb.create_sheet('Thong_So'), r)
    _assumptions(wb.create_sheet('Gia_Dinh_Gioi_Han'))
    path = out_dir / f"Bao_Cao_Tong_Hop_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
    wb.save(path)
    try:
        wb.save(out_dir / 'Bao_Cao_Tong_Hop_Moi_Nhat.xlsx')
    except PermissionError:
        print('Cảnh báo: Bao_Cao_Tong_Hop_Moi_Nhat.xlsx đang mở trong Excel nên chưa cập nhật; xem file có dấu thời gian.', flush=True)
    return path


def _overview(ws, r, ratio):
    ws.title = 'Tong_Quan'
    n, kh = r['so_ngay'], r['ke_hoach']
    s = Sheet(ws, [16, 38, 13, 13, 13, 13, 12, 14, 15, 44])
    s.title('BÁO CÁO MÔ PHỎNG TỔNG — 4 MODULE CHẠY CÙNG NHAU',
            f'Docking → Kho tự động → Sorting → Vận chuyển khu 4 tầng chạy trong 1 mô hình (controller.py), bàn giao thật giữa các khâu. '
            f'Kỳ đánh giá: {n} ca × {r["ca_s"] / 3600:g} giờ. Xuất lúc {r["thoi_diem_xuat"]}. Thời gian máy chạy: {r["wall_s"] / 60:.0f} phút.')

    s.section('A. KẾ HOẠCH MỖI CA (TỪ 4 FILE CẤU HÌNH MODULE)', 10)
    s.header(['Khâu', 'Nội dung', 'Mỗi ca', 'Đơn vị', 'Nguồn'])
    for row in [('Docking', 'Xe tải đến (đều trong ca)', kh['xe'], 'xe', 'docking_config.json'),
                ('Docking', f"Pallet tới buffer kho (chẵn{' + lẻ >10' if kh['gt10_di_kho'] else ''})", kh['pallet_kho'], 'pallet', 'docking_config.json'),
                ('Docking', 'Pallet lẻ tới cấp băng sorting', kh['pallet_sorting'], 'pallet', 'docking_config.json'),
                ('Kho tự động', 'Lệnh xuất (bóc hết + xuất tạm), đều trong ca', kh['lenh_xuat'], 'lệnh', 'kho_config.json'),
                ('Sorting', 'Thùng lẻ lên băng', kh['thung_le'], 'thùng', 'kế hoạch xe tải'),
                ('Vận chuyển', 'Thùng pallet kho vào U2', kh['thung_u2'], 'thùng', 'kho_config.json'),
                ('Vận chuyển', 'Nhu cầu đóng gói P1', kh['p1'] or 'liên tục', 'thùng', 'van_chuyen_config.json')]:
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
            ('Kho → Vận chuyển', 'Cổng xuất tầng chờ Zone 05 kéo pallet', b['cong_cho_z05_keo_s'], 's', 'Module 2: 40 giây'),
            ('Vận chuyển (Z05)', 'Xuất tạm: bắt đầu bóc → đưa pallet dư về', b['xuat_tam_boc_den_hoan_s'], 's', 'Module 2: 600 giây'),
            ('Vận chuyển → Kho', 'Pallet hoàn: bắt đầu đưa về → cất xong vào kệ', b['hoan_bat_dau_den_cat_phut'], 'min', 'Module 2: đo riêng phần kho'),
            ('Sorting → Vận chuyển', 'Thùng chạy băng: lên băng → đầu nhánh', b['bang_tai_s'], 's', 'Module 3 và 4 tách tại đầu nhánh'),
            ('Sorting → Vận chuyển', 'Thùng chờ ở đầu nhánh tới khi U1 mở', b['thung_cho_u1_phut'], 'min', 'Module 3: U1 nhận ngay'),
            ('Kho → Vận chuyển', 'Lệnh xuất → pallet ra cổng tầng', b['lenh_den_cong_phut'], 'min', 'Module 4: pallet lên cổng khi có chỗ')]:
        conv = (lambda v: hms(v / 60)) if unit == 's' else hms
        s.line([name, how, conv(st['tb']), conv(st['p95']), conv(st['max']), st['n'], '', '', '', assume], fmt={6: '#,##0'})
    s.line(['Vận chuyển → Kho', 'Pallet hàng lẻ dư hoàn kho / ca', f"{b['pallet_hoan_le_ca']:.1f}", '', '', '', '', '', '', 'Module 2: 36 pallet/ca'])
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
    exp_odd = r['ke_hoach']['thung_le'] * float(r['tham_so']['controller'].get('odd_return_ratio', .3)) / \
        float(r['tham_so']['controller'].get('odd_return_cartons_per_pallet', 30))
    for row in short:
        why = 'khâu trước giao thiếu'
        if row['chi_tieu'].startswith('Hoàn kho') and r['ban_giao']['pallet_hoan_le_ca'] < 0.9 * exp_odd:
            why = (f"chỉ {r['ban_giao']['pallet_hoan_le_ca']:.1f}/{exp_odd:.1f} pallet hàng lẻ dư mỗi ca được gom: Zone 05 chỉ gom khi tầng "
                   'không còn pallet kho đang bóc, mà Zone 05 luôn bận do U2 chậm → thùng lẻ dồn lại')
        s.text(f"Thiếu đầu vào — {row['module']}: {row['chi_tieu']} theo kịp phần được giao ({row['dau_vao']:,}); {why}.")
    busy = sorted(r['nguon_luc'], key=lambda x: -x['lam_viec'])[:3]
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
    ch.title = 'Pallet: tới buffer kho, cất kho, ra cổng tầng, Zone 05 kéo (mỗi ca)'
    for i in (1, 3, 4, 9):
        ch.add_data(Reference(ws, min_col=1, max_col=n + 1, min_row=first + i, max_row=first + i), from_rows=True, titles_from_data=True)
    ch.set_categories(Reference(ws, min_col=2, max_col=n + 1, min_row=first - 1))
    ch.height, ch.width = 9, 22
    ws.add_chart(ch, f'B{s.row + 2}')


def _resources(ws, r):
    s = Sheet(ws, [16, 34, 11, 13, 13, 13])
    s.title('HIỆU SUẤT NGUỒN LỰC TRONG MÔ PHỎNG TỔNG', 'Làm việc + Chờ + Rảnh = 100% thời gian kỳ. Chờ = có việc nhưng phải đợi nguồn lực khác.')
    s.header(['Module', 'Nguồn lực', 'Số lượng', 'Làm việc', 'Chờ', 'Rảnh'])
    for x in r['nguon_luc']:
        s.line([x['module'], x['ten'], x['so_luong'], x['lam_viec'] / 100, x['cho'] / 100, x['ranh'] / 100], fmt={4: '0.0%', 5: '0.0%', 6: '0.0%'})
    s.gap()
    s.section('Lộ tuyến AGV (chuyến cả kỳ)', 6)
    s.header(['Mã', 'Lộ tuyến', 'Chuyến', 'Chuyến / ca'])
    names = {'UNP-U1T': 'a+b — trolley U1', 'UNP-U2T': 'a+b — trolley U2', 'UNP-U1R': 'c+d — rack U1', 'UNP-U2R': 'c+d — rack U2',
             'PK-P1R': 'e — rack hàng ra P1', 'PK-P1T': 'f — trolley thùng rỗng ra P1'}
    for code, cnt in r['lo_tuyen_agv'].items():
        s.line([code, names.get(code, code), cnt, cnt / r['so_ngay']], fmt={3: '#,##0', 4: '#,##0.0'})
    gt = r['giao_thong_agv']
    s.text(f"Giao thông AGV khu 4 tầng: {gt.get('trips', 0):,} lượt chạy, chờ đường TB {gt.get('wait_s', 0) / max(1, gt.get('trips', 1)):.1f} giây/lượt, "
           f"lớn nhất {gt.get('max_wait_s', 0):.0f} giây.")


def _inputs(ws, r):
    s = Sheet(ws, [22, 40, 50])
    s.title('THÔNG SỐ ĐÃ DÙNG', 'Lấy từ 4 file cấu hình module; cột 3 là giá trị đưa vào controller.py.')
    s.header(['Module', 'Khoá', 'Giá trị'])
    for mod, cfg in r['tham_so']['module'].items():
        for k, v in cfg.items():
            s.line([mod, k, str(v)])


def _assumptions(ws):
    s = Sheet(ws, [118])
    s.title('GIẢ ĐỊNH, GIỚI HẠN VÀ CÁCH ĐỌC', 'Quy tắc đầy đủ: modules/tong_hop/QUY_TAC_TONG_HOP.md')
    for t in [
        'Mô phỏng tổng chạy controller.main của mô hình toàn nhà máy: không có điểm bàn giao giả lập — Docking giao pallet thật vào buffer, '
        'xe nâng kho lấy đi; kho đưa pallet thật ra cổng tầng, Zone 05 kéo đi; pallet hoàn đi ngược thang xuất về kệ; thùng lẻ đi băng tải tới U1.',
        'Thông số lấy từ 4 file cấu hình module (một nguồn duy nhất). Các quyết định khi làm module đã nằm trong code dùng chung: pallet lẻ >10 '
        'đi kho, phân công công nhân dock theo thứ tự đến, 30% thùng lẻ mỗi tầng hoàn kho, lệnh xuất đều trong ca, nhu cầu P1.',
        'Chạy nhanh với bước 0,25 giây (chu kỳ công nhân tính theo thời gian như Module 3, 4); Module 2 chạy riêng dùng 0,1 giây.',
        'Số ô buffer / vị trí cấp băng / thiết bị theo CAD. Tồn kho đầu kỳ theo kho_config.json.',
        'Cột "Chạy riêng" lấy từ reports/<module>/ket_qua_*.json (lần chạy riêng gần nhất), quy về cùng số ca.',
        'Đầu vào kế hoạch rải đều trong ca; không mô phỏng sự cố thiết bị, nghỉ giữa ca.',
    ]:
        s.para(t)
