"""Excel report of Module 1 - Docking (openpyxl). Layout follows Long_Chau_Tong_Hop_Bao_Cao.xlsx:
input -> output -> requirement -> fulfilment -> verdict, then the performance of every resource."""
import math
import sys
from datetime import datetime
from pathlib import Path

from openpyxl import Workbook
from openpyxl.chart import BarChart, LineChart, Reference
from openpyxl.styles import Alignment, Font

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from report_common import save_workbook, OK, BAD, WRAP, Sheet, hms as _hms  # noqa: E402


def dest_text(r, dest):
    """Which pallet types go to a destination ('kho' = warehouse buffer, 'sorting' = conveyor feed)."""
    gt10_kho = r['le_gt10_di_kho']
    if dest == 'kho':
        return 'chẵn + lẻ >10' if gt10_kho else 'chẵn'
    return 'lẻ <10' if gt10_kho else 'lẻ >10 + lẻ <10'


def evaluate(r):
    """Requirements vs simulated output.

    Trucks arrive evenly until the end of the shift, so the last ones are unloaded at the start of the next shift and
    daily counts move by +-1..2 trucks around the plan. The verdict therefore uses (1) the totals of the whole period,
    (2) a truck backlog at shift end that must not grow, (3) every daily plan finished no later than the shift end plus
    the unloading time of one truck. Daily figures of the steady days 2..N are shown for reference."""
    days = r['ngay']
    steady = days[1:] if len(days) > 1 else days
    req, tg, n = r['yeu_cau_ngay'], r['tong'], len(days)
    allow = r['xe_vat_ky_cho_phep']
    rows = []
    for key, name, how in [
            ('xe', 'Xe tải được giải phóng', 'Xe đã dỡ xong thùng cuối'),
            ('thung', 'Thùng dỡ và xếp pallet', 'Thùng trên pallet đã giao tới buffer'),
            ('pallet_kho', f'Pallet tới buffer nhập kho tự động ({dest_text(r, "kho")})', 'Pallet đã đặt vào ô buffer kho'),
            ('pallet_sorting', f'Pallet tới vị trí cấp băng tải sorting ({dest_text(r, "sorting")})', 'Pallet đã đặt vào vị trí cấp băng')]:
        plan = req[key] * n
        # Pass threshold: the plan minus the work of the trucks that straddle the end of the period. Fulfilment is
        # always measured against the full plan, so it never exceeds 100% through this allowance.
        need = plan - math.ceil(allow * req[key] / req['xe'])
        got = tg[key]
        day_key = 'xe_giai_phong' if key == 'xe' else key
        vals = [d[day_key] for d in steady]
        rows.append({'chi_tieu': name,
                     'cach_tinh': f'{how} trong {n} ca. ĐẠT khi ≥ {need:,} (kế hoạch trừ phần của {allow} xe đến sát cuối kỳ)',
                     'yeu_cau': plan, 'thuc_te': got, 'tb_ngay': sum(vals) / len(vals), 'min_ngay': min(vals),
                     'dap_ung': got / plan if plan else 1.0, 'ket_qua': OK if got >= need else BAD})
    # Backlog: trucks that arrived but were not unloaded at shift end. A stable value (about the trucks arriving within
    # one unloading time) is normal; capacity below demand shows as a backlog that keeps growing from shift to shift.
    backlog = [d['xe_ton_cuoi_ca'] for d in steady]
    half = max(1, len(backlog) // 2)
    first_avg = sum(backlog[:half]) / half
    second_avg = sum(backlog[-half:]) / half
    rows.append({'chi_tieu': 'Xe tồn cuối ca không tăng dần',
                 'cach_tinh': 'Xe đã đến nhưng chưa dỡ xong lúc hết ca. So TB nửa sau với nửa đầu của các ngày ổn định',
                 'yeu_cau': f'nửa sau ≤ nửa đầu + 1 ({first_avg + 1:.1f} xe)', 'thuc_te': f'nửa sau {second_avg:.1f} xe (max {max(backlog)})',
                 'tb_ngay': sum(backlog) / len(backlog), 'min_ngay': min(backlog), 'dap_ung': None,
                 'ket_qua': OK if second_avg <= first_avg + 1 else BAD})
    done = [d['ke_hoach_xong_gio'] for d in days if d['ke_hoach_xong_gio'] is not None]
    rows.append({'chi_tieu': 'Thời điểm xong kế hoạch ngày',
                 'cach_tinh': 'Pallet cuối của các xe thuộc kế hoạch ngày được giao tới buffer, tính từ đầu ca',
                 'yeu_cau': '—', 'thuc_te': f'chậm nhất {max(done):.2f} giờ' if done else 'chưa xong',
                 'tb_ngay': sum(done) / len(done) if done else None, 'min_ngay': min(done) if done else None,
                 'dap_ung': None, 'ket_qua': 'THAM KHẢO'})
    return rows, steady


def export(r, out_dir):
    out_dir = Path(out_dir)
    wb = Workbook()
    _overview(wb.active, r)
    _days(wb.create_sheet('Theo_Ngay'), r)
    _hours(wb.create_sheet('Theo_Gio'), r)
    _docks(wb.create_sheet('Cua_Dock'), r)
    _trucks(wb.create_sheet('Xe_Tai'), r)
    _pallets(wb.create_sheet('Pallet'), r)
    _assumptions(wb.create_sheet('Gia_Dinh_Gioi_Han'), r)
    stamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    path = out_dir / f'Bao_Cao_Docking_{stamp}.xlsx'
    save_workbook(wb, path)
    try:
        save_workbook(wb, out_dir / 'Bao_Cao_Docking_Moi_Nhat.xlsx')
    except PermissionError:
        print('Cảnh báo: Bao_Cao_Docking_Moi_Nhat.xlsx đang mở trong Excel nên chưa cập nhật; xem file có dấu thời gian.', flush=True)
    return path


def _overview(ws, r):
    ws.title = 'Tong_Quan'
    p, c = r['thong_so'], r['cau_hinh']
    days = len(r['ngay'])
    shift_h = p['cycle_duration_s'] / 3600
    s = Sheet(ws, [30, 42, 16, 16, 14, 13, 14, 60])
    s.title('BÁO CÁO MODULE 1 — DOCKING',
            f"Nhập hàng từ dock tới buffer nhập kho tự động và vị trí cấp băng tải sorting. Kỳ đánh giá: {days} ca × "
            f"{shift_h:g} giờ. Xuất lúc {r['thoi_diem_xuat']}. Thời gian máy chạy: {r['wall_s']:.0f} giây.")

    s.section('A. THÔNG SỐ ĐẦU VÀO', 8)
    s.header(['Nhóm', 'Thông số', 'Giá trị', 'Đơn vị', 'Ghi chú'])
    interval = p['inbound_truck_interval_s']
    lo, hi = p['dock_carton_s_range']
    wlo, whi = p['worker_walk_speed_range_mps']
    for row in [
        ('Thời gian', 'Số ca mô phỏng', days, 'ca', '1 ca/ngày, các ca chạy nối tiếp'),
        ('Thời gian', 'Thời gian vận hành 1 ca', shift_h, 'giờ', ''),
        ('Đầu vào', 'Số xe tải / ca', p['inbound_trucks_per_day'], 'xe', f"Xe đến đều, dừng nhận {float(p.get('last_order_before_end_s') or 0) / 60:.0f} phút trước khi hết ca"),
        ('Đầu vào', 'Khoảng cách giữa 2 xe', interval, 'giây', f"Bằng {shift_h:g} giờ / {p['inbound_trucks_per_day']} xe = {interval / 60:.1f} phút"),
        ('Đầu vào', 'Số thùng / xe', p['inbound_cartons_per_truck'], 'thùng', 'Mỗi xe có cả hàng chẵn và lẻ'),
        ('Đầu vào', 'Pallet chẵn / ca', p['warehouse_inbound_target'], 'pallet', 'Đi buffer nhập kho tự động'),
        ('Đầu vào', 'Pallet lẻ > 10 thùng/SKU / ca', p['warehouse_inbound_odd_gt10_target'], 'pallet',
         'Đi buffer nhập kho tự động (thao tác như pallet chẵn)' if r['le_gt10_di_kho'] else 'Đi vị trí cấp băng tải sorting'),
        ('Đầu vào', 'Pallet lẻ < 10 thùng/SKU / ca', p['warehouse_inbound_odd_lt10_target'], 'pallet', 'Đi vị trí cấp băng tải sorting'),
        ('Thiết bị', 'Số cửa dock sử dụng', r['so_cua_dock'], 'cửa', f"ID theo CAD: {r['cua_dock_ids']}"),
        ('Thiết bị', 'Xe nâng tay / cửa', 2, 'xe', 'Xe 1 kéo pallet đi, xe 2 ở lại xếp pallet tiếp'),
        ('Thiết bị', f'Ô buffer nhập kho ({dest_text(r, "kho")})', r['buffer_chan'], 'ô', 'Bàn giao cho Module 2 - Kho tự động'),
        ('Thiết bị', f'Vị trí cấp băng sorting ({dest_text(r, "sorting")})', r['buffer_le'], 'vị trí', 'Bàn giao cho Module 3 - Sorting'),
        ('Nhân sự', 'Công nhân dock dùng chung', r['cong_nhan'], 'người', f"Tối đa {p['dock_workers_per_truck']} người / xe"),
        ('Thao tác', 'Dỡ 1 thùng + xếp lên pallet', f'{lo:g} – {hi:g}', 'giây/thùng', 'Ngẫu nhiên đều; pallet đầy trong 3 – 5 phút'),
        ('Thao tác', 'Đặt pallet trống', p['dock_stage_pallet_s'], 'giây/pallet', 'Mọi pallet'),
        ('Thao tác', 'Scan mã pallet', p['dock_pallet_scan_s'], 'giây/pallet', f'Chỉ pallet đi kho ({dest_text(r, "kho")})'),
        ('Thao tác', 'Scan SKU + nhập số lượng', p['dock_sku_entry_s'], 'giây/pallet', f'Chỉ pallet đi kho ({dest_text(r, "kho")})'),
        ('Thao tác', 'Quấn màng', p['dock_wrap_s'], 'giây/pallet', f'Chỉ pallet đi kho ({dest_text(r, "kho")})'),
        ('Thao tác', 'Vận tốc đi bộ / kéo pallet', f'{wlo:g} – {whi:g} / {p["dock_pallet_speed"]:g}', 'm/s', ''),
        ('Khâu sau', 'Pallet nằm ở buffer kho trước khi Module 2 lấy', p['even_buffer_hold_s'], 'giây', '0 = lấy ngay (khâu sau không giới hạn)'),
        ('Khâu sau', 'Pallet chiếm vị trí cấp băng trước khi Module 3 bốc hết', p['odd_buffer_hold_s'], 'giây', '0 = bốc hết ngay (khâu sau không giới hạn)'),
    ]:
        s.line(row, fmt={3: 'General'})
    s.gap()

    rows, steady = evaluate(r)
    first, last = steady[0]['ngay'], steady[-1]['ngay']
    s.section('B. ĐẦU RA SO VỚI YÊU CẦU', 8)
    s.note(f'Chỉ đếm việc xong trong {days} ca. Xe đến sát cuối kỳ không thể xong trong kỳ: cho phép {r["xe_vat_ky_cho_phep"]} xe '
           f'(= số xe đến trong {r["giai_phong_xe_nhanh_nhat_phut"]:.0f} phút dỡ nhanh nhất của 1 xe, cộng 1).')
    s.note(f'Cột "TB / ngày" và "Ngày thấp nhất" lấy ngày {first} – {last} (ngày 1 bắt đầu với dock trống); '
           'số theo ngày dao động ±1–2 xe vì xe đến cuối ca được dỡ ở đầu ca sau.')
    s.header(['Chỉ tiêu', 'Cách tính', 'Kế hoạch', 'Thực tế', 'TB / ngày', 'Ngày thấp nhất', 'Đáp ứng', 'Đánh giá'])
    for e in rows:
        s.line([e['chi_tieu'], e['cach_tinh'], e['yeu_cau'], e['thuc_te'], e['tb_ngay'], e['min_ngay'], e['dap_ung'], e['ket_qua']],
               fmt={3: '#,##0', 4: '#,##0', 5: '#,##0.0', 6: '#,##0.0', 7: '0.0%'}, verdict_col=8)
    s.gap()

    period_h = r['ky_danh_gia_s'] / 3600
    tg = r['tong']
    s.section('C. TẦN SUẤT ĐẦU VÀO / ĐẦU RA CỦA CÔNG ĐOẠN', 8)
    s.header(['Dòng hàng', 'Đầu vào', 'Tần suất vào / giờ', 'Tần suất ra / giờ', 'Nhịp ra TB (giây)', 'Ra / vào', '', 'Ghi chú'])
    req = r['yeu_cau_ngay']
    note = (f'Tần suất ra = sản lượng trong {period_h:g} giờ / {period_h:g} giờ. Sau kỳ còn {r["sau_ky"]["xe"]} xe, '
            f'{r["sau_ky"]["pallet"]} pallet, dỡ nốt trong {r["sau_ky"]["gio"]:.2f} giờ.')
    for k, (name, need, got, unit) in enumerate([('Xe tải', req['xe'], tg['xe'], 'xe'), ('Thùng', req['thung'], tg['thung'], 'thùng'),
                                                 (f'Pallet → buffer kho ({dest_text(r, "kho")})', req['pallet_kho'], tg['pallet_kho'], 'pallet'),
                                                 (f'Pallet → cấp băng sorting ({dest_text(r, "sorting")})', req['pallet_sorting'], tg['pallet_sorting'], 'pallet')]):
        rin = need / shift_h
        rout = got / period_h
        s.line([name, f'{need:,} {unit}/ca', rin, rout, 3600 / rout if rout else None, rout / rin if rin else None, '',
                note if k == 0 else ''], fmt={3: '#,##0.00', 4: '#,##0.00', 5: '#,##0.0', 6: '0.0%'})
    s.gap()

    s.section('D. HIỆU SUẤT ĐỐI TƯỢNG', 8)
    s.header(['Đối tượng', 'Cách đọc', 'Số lượng', 'Làm việc', 'Chờ', 'Rảnh', '', 'Ghi chú'])
    work, wait = r['cn_lam_viec_pct'] / 100, r['cn_cho_pct'] / 100
    s.line(['Công nhân dock (tổng)', 'Thời gian được giao xe (chính + hỗ trợ) / quỹ thời gian', r['cong_nhan'], work, wait, 1 - work - wait, '',
            f"Người rảnh tự sang hỗ trợ xe khác ({r['cn_ho_tro_lan']} lượt, {r['cn_ho_tro_gio']:.1f} giờ)."], fmt={4: '0.0%', 5: '0.0%', 6: '0.0%'})
    s.line(['  trong đó: vai trò chính', 'Người phụ trách xe (1 người / xe)', r['cong_nhan'], r['cn_chinh_pct'] / 100, None, None, '',
            'Phần việc tối thiểu bắt buộc. Phần còn lại là hỗ trợ, có thể cắt giảm nếu thiếu người.'], fmt={4: '0.0%'})
    s.line(['  trong đó: vai trò hỗ trợ', 'Người thứ 2 trên xe', r['cong_nhan'], r['cn_ho_tro_pct'] / 100, None, None, '',
            'Hỗ trợ rút ngắn thời gian dỡ xe; rời đi ngay khi có xe mới chờ người.'], fmt={4: '0.0%'})
    dock = r['dock_ban_pct'] / 100
    s.line(['Cửa dock', 'Thời gian có xe và đang xử lý / quỹ thời gian', r['so_cua_dock'], dock, None, 1 - dock, '',
            f"Xe đỗ tại cửa {r['xe_tai_dock_pct']:.1f}% thời gian; phần còn lại là giao pallet cuối."], fmt={4: '0.0%', 6: '0.0%'})
    for key, name, n in [('chan', f'Buffer nhập kho ({dest_text(r, "kho")})', r['buffer_chan']),
                         ('le', f'Vị trí cấp băng sorting ({dest_text(r, "sorting")})', r['buffer_le'])]:
        avg, mx = r[f'buffer_{key}_tb'], r[f'buffer_{key}_max']
        s.line([name, 'Số ô có pallet: trung bình / lớn nhất', n, avg / n, None, 1 - avg / n, '',
                f'TB {avg:.2f} ô, lớn nhất {mx:.0f}/{n} ô. Phụ thuộc thời gian khâu sau giữ pallet.'], fmt={4: '0.0%', 6: '0.0%'})
    s.gap()

    s.section('E. THỜI GIAN XỬ LÝ', 8)
    s.header(['Chỉ tiêu', 'Cách tính', 'Trung bình', 'P95', 'Lớn nhất', 'Nhỏ nhất', '', 'Ghi chú'])
    for key, name, how in [('giai_phong_xe_phut', 'Thời gian giải phóng 1 xe', 'Xe đến → dỡ xong thùng cuối'),
                           ('cho_dock_phut', 'Xe chờ cửa dock trống', 'Xe đến → vào cửa'),
                           ('cho_cong_nhan_phut', 'Xe chờ công nhân', 'Vào cửa → có người phụ trách'),
                           ('dock_ban_phut_xe', 'Cửa bận cho 1 xe', 'Vào cửa → giao xong pallet cuối')]:
        st = r[key]
        s.line([name, how, _hms(st['tb']), _hms(st['p95']), _hms(st['max']), _hms(st['min']), '', 'giờ:phút:giây'])
    s.gap()

    s.section('F. KẾT LUẬN', 8)
    verdict = all(e['ket_qua'] != BAD for e in rows)
    lines = [f"{'ĐẠT' if verdict else 'KHÔNG ĐẠT'}: với {r['so_cua_dock']} cửa và {r['cong_nhan']} công nhân, khu dock "
             f"{'xử lý kịp' if verdict else 'không xử lý kịp'} {req['xe']} xe / {req['thung']:,} thùng mỗi ca."]
    done = [d['ke_hoach_xong_gio'] for d in r['ngay'] if d['ke_hoach_xong_gio'] is not None]
    if done:
        last_arrival_h = (req['xe'] - 1) * p['inbound_truck_interval_s'] / 3600
        cutoff_h = shift_h - r['dock_ban_phut_xe']['p95'] / 60
        lines.append(f"Xe đến đều tới {last_arrival_h:.2f} giờ nên kế hoạch ngày xong lúc {sum(done) / len(done):.2f} giờ (chậm nhất "
                     f"{max(done):.2f} giờ). Nếu ca cứng {shift_h:g} giờ thì xe cuối cần đến trước khoảng {cutoff_h:.2f} giờ.")
    lines.append(f"Thời gian giải phóng xe TB {_hms(r['giai_phong_xe_phut']['tb'])}, P95 {_hms(r['giai_phong_xe_phut']['p95'])}. "
                 f"Xe chờ người TB {_hms(r['cho_cong_nhan_phut']['tb'])}, lớn nhất {_hms(r['cho_cong_nhan_phut']['max'])}.")
    crew, dock = r['cn_lam_viec_pct'], r['dock_ban_pct']
    tight, spare = (('Công nhân', crew), ('cửa dock', dock)) if crew >= dock else (('Cửa dock', dock), ('công nhân', crew))
    main_role = f", vai trò chính {r['cn_chinh_pct']:.1f}%" if tight[0] == 'Công nhân' else ''
    lines.append(f"{tight[0]} là nguồn lực sát giới hạn nhất ({tight[1]:.1f}% thời gian có việc{main_role}); "
                 f"{spare[0]} {spare[1]:.1f}% thời gian bận.")
    lines.append('Kết quả giả định khâu sau lấy pallet ngay. Khi ghép với Module 2 và 3, cần nhập thời gian giữ pallet thực tế để kiểm tra buffer.')
    for t in lines:
        s.text(t, bold=(t is lines[0]), color=('006100' if verdict else '9C0006') if t is lines[0] else '000000')
    ws.freeze_panes = 'A4'


def _days(ws, r):
    s = Sheet(ws, [8, 11, 11, 13, 12, 13, 13, 10, 10, 10, 13, 13, 12, 12, 12, 12, 11, 12, 12, 12])
    s.title('KẾT QUẢ THEO NGÀY', 'Mỗi dòng là 1 ca. Số liệu tính trong cửa sổ thời gian của ca (gồm cả xe ca trước chuyển sang).')
    s.header(['Ngày', 'Xe đến', 'Xe giải phóng', 'Xe tồn cuối ca', 'Thùng', f'Pallet → buffer kho ({dest_text(r, "kho")})',
              f'Pallet → cấp băng ({dest_text(r, "sorting")})', 'trong đó: chẵn', 'lẻ >10', 'lẻ <10',
              'Kế hoạch ngày xong (giờ từ đầu ca)', 'Giải phóng xe TB (phút)', 'Giải phóng xe max (phút)',
              'Chờ người TB (phút)', 'CN có việc %', 'CN vai trò chính %', 'CN chờ %', 'Lượt hỗ trợ', 'Giờ hỗ trợ', 'Cửa dock bận %'])
    first = s.row
    for d in r['ngay']:
        s.line([d['ngay'], d['xe_den'], d['xe_giai_phong'], d['xe_ton_cuoi_ca'], d['thung'], d['pallet_kho'], d['pallet_sorting'],
                d['pallet_chan'], d['pallet_le_gt10'], d['pallet_le_lt10'], d['ke_hoach_xong_gio'], d['giai_phong_xe_phut']['tb'],
                d['giai_phong_xe_phut']['max'], d['cho_cong_nhan_phut']['tb'], d['cn_lam_viec_pct'], d['cn_chinh_pct'],
                d['cn_cho_pct'], d['cn_ho_tro_lan'], d['cn_ho_tro_gio'], d['dock_ban_pct']],
               fmt={11: '0.00', 12: '0.0', 13: '0.0', 14: '0.0', 15: '0.0', 16: '0.0', 17: '0.00', 19: '0.0', 20: '0.0'})
    last = s.row - 1
    s.note('"Kế hoạch ngày xong": lúc pallet cuối của các xe thuộc kế hoạch ngày đó được giao (vượt 8 giờ vì xe cuối đến sát cuối ca).')
    ch = BarChart()
    ch.title = 'Pallet ra buffer theo ngày'
    ch.y_axis.title = 'pallet'
    ch.add_data(Reference(ws, min_col=6, max_col=7, min_row=first - 1, max_row=last), titles_from_data=True)
    ch.set_categories(Reference(ws, min_col=1, min_row=first, max_row=last))
    ch.grouping = 'stacked'
    ch.overlap = 100
    ch.height, ch.width = 8, 18
    ws.add_chart(ch, f'B{s.row + 1}')
    ws.freeze_panes = ws.cell(first, 2)


def _hours(ws, r):
    s = Sheet(ws, [8, 8, 10, 9, 12, 11, 10, 10, 12, 12, 11, 12, 12, 11])
    shift_h = int(r['thong_so']['cycle_duration_s'] // 3600)
    s.title('KẾT QUẢ THEO GIỜ', 'Phần 1: trung bình theo giờ trong ca (các ngày ổn định). Phần 2: từng giờ của cả kỳ.')
    steady_days = {d['ngay'] for d in (r['ngay'][1:] if len(r['ngay']) > 1 else r['ngay'])}
    s.section('1. TRUNG BÌNH THEO GIỜ TRONG CA', 12)
    s.header(['Giờ trong ca', 'Xe đến', 'Xe giải phóng', 'Pallet → kho', 'Pallet → sorting', 'Thùng', 'CN có việc %',
              'CN vai trò chính %', 'Cửa dock bận %', 'Buffer kho TB', 'Buffer sorting TB', 'Xe chờ cửa TB'])
    first = s.row
    for hh in range(1, shift_h + 1):
        rows = [h for h in r['gio'] if h['gio_trong_ca'] == hh and h['ngay'] in steady_days]
        n = max(1, len(rows))
        avg = lambda k: sum(x[k] for x in rows) / n  # noqa: E731
        s.line([hh, avg('xe_den'), avg('xe_giai_phong'), avg('pallet_kho'), avg('pallet_sorting'), avg('thung'), avg('cn_lam_viec_pct'),
                avg('cn_chinh_pct'), avg('dock_ban_pct'), avg('buffer_chan_tb'), avg('buffer_le_tb'), avg('xe_cho_tb')],
               fmt={k: '0.0' for k in range(2, 13)})
    last = s.row - 1
    ch = LineChart()
    ch.title = 'Pallet ra buffer theo giờ trong ca'
    ch.y_axis.title = 'pallet / giờ'
    ch.x_axis.title = 'giờ trong ca'
    ch.add_data(Reference(ws, min_col=4, max_col=5, min_row=first - 1, max_row=last), titles_from_data=True)
    ch.set_categories(Reference(ws, min_col=1, min_row=first, max_row=last))
    ch.height, ch.width = 8, 16
    ws.add_chart(ch, f'N{first - 1}')
    s.gap()
    s.section('2. TỪNG GIỜ', 12)
    s.header(['Giờ', 'Ngày', 'Giờ trong ca', 'Xe đến', 'Xe giải phóng', 'Pallet → kho', 'Pallet → sorting', 'Thùng', 'CN có việc %',
              'CN chờ %', 'Cửa dock bận %', 'Buffer kho TB', 'Buffer sorting TB', 'Xe chờ cửa TB'])
    for h in r['gio']:
        s.line([h['gio'], h['ngay'], h['gio_trong_ca'], h['xe_den'], h['xe_giai_phong'], h['pallet_kho'], h['pallet_sorting'], h['thung'],
                h['cn_lam_viec_pct'], h['cn_cho_pct'], h['dock_ban_pct'], h['buffer_chan_tb'], h['buffer_le_tb'], h['xe_cho_tb']],
               fmt={9: '0.0', 10: '0.00', 11: '0.0', 12: '0.00', 13: '0.00', 14: '0.00'})


def _docks(ws, r):
    s = Sheet(ws, [10, 10, 12, 12, 12, 14, 14, 18])
    s.title('THỐNG KÊ THEO CỬA DOCK', 'Bận = từ lúc xe vào cửa tới lúc giao xong pallet cuối của xe.')
    s.header(['Cửa (ID CAD)', 'Số xe', 'Pallet → kho', 'Pallet → sorting', 'Thùng', 'Bận %', 'Chờ buffer/lối đi %', 'Công nhân TB tại cửa'])
    for d in r['cua_dock']:
        s.line([d['dock'], d['xe'], d['pallet_kho'], d['pallet_sorting'], d['thung'], d['ban_pct'], d['cho_pct'], d['cong_nhan_tb']],
               fmt={6: '0.0', 7: '0.00', 8: '0.00'})


def _trucks(ws, r):
    s = Sheet(ws, [8, 8, 9, 13, 13, 13, 13, 12, 12, 12, 9, 9])
    s.title('CHI TIẾT XE TẢI', 'Mốc thời gian tính bằng giờ từ đầu kỳ mô phỏng.')
    s.header(['Xe', 'Ngày', 'Cửa', 'Đến (giờ)', 'Vào cửa (giờ)', 'Có người (giờ)', 'Dỡ xong (giờ)', 'Chờ cửa (phút)',
              'Chờ người (phút)', 'Giải phóng (phút)', 'Pallet', 'Thùng'])
    for t in r['xe']:
        h = lambda k: t[k] / 3600 if k in t else None  # noqa: E731
        s.line([t['truck'], t['day'], t.get('dock'), h('arrival_s'), h('docked_s'), h('crew_s'), h('departed_s'),
                (t['docked_s'] - t['arrival_s']) / 60 if 'docked_s' in t else None,
                (t['crew_s'] - t['docked_s']) / 60 if 'crew_s' in t else None,
                (t['departed_s'] - t['arrival_s']) / 60 if 'departed_s' in t else None, t['pallets'], t['cartons']],
               fmt={4: '0.000', 5: '0.000', 6: '0.000', 7: '0.000', 8: '0.0', 9: '0.0', 10: '0.0'})
    ws.freeze_panes = 'A5'


def _pallets(ws, r):
    s = Sheet(ws, [8, 8, 8, 8, 10, 16, 9, 9, 14, 14, 14])
    s.title('CHI TIẾT PALLET', 'Xếp xong = thùng cuối đã lên pallet. Tới buffer = pallet đã kéo tới ô và hạ xuống.')
    s.header(['Pallet', 'Xe', 'Ngày', 'Cửa', 'Loại', 'Đích', 'Thùng', 'Ô', 'Xếp xong (giờ)', 'Tới buffer (giờ)', 'Rời buffer (giờ)'])
    for p in r['pallet']:
        h = lambda k: p[k] / 3600 if k in p else None  # noqa: E731
        s.line([p['pallet'], p['truck'], p['day'], p['dock'], {'chan': 'Chẵn', 'le_gt10': 'Lẻ >10', 'le_lt10': 'Lẻ <10'}[p['loai']],
                'Buffer kho' if p['kind'] == 'even' else 'Cấp băng sorting', p['cartons'], p['buffer'], h('stacked_s'),
                h('delivered_s'), h('released_s')], fmt={9: '0.000', 10: '0.000', 11: '0.000'})
    ws.freeze_panes = 'A5'


def _assumptions(ws, r):
    s = Sheet(ws, [110])
    s.title('GIẢ ĐỊNH, GIỚI HẠN VÀ CÁCH ĐỌC', 'Quy tắc đầy đủ: modules/docking/QUY_TAC_DOCKING.md')
    for t in [
        'Phạm vi: từ lúc xe tải đến cổng tới lúc pallet được đặt vào buffer nhập kho tự động (chẵn) hoặc vị trí cấp băng tải sorting (lẻ).',
        'Đầu vào đều: xe đến cách nhau đúng (thời gian ca / số xe). Loại và số thùng của từng pallet được biết trước từ kế hoạch xe.',
        'Mỗi xe chia đều thùng cho các pallet của xe (28 – 34 thùng/pallet). Kế hoạch giống nhau mọi ngày.',
        'Thời gian dỡ + xếp 1 thùng ngẫu nhiên trong khoảng cấu hình (seed cố định nên chạy lại cho cùng kết quả).',
        'Khâu sau thay bằng thời gian giữ pallet cố định tại buffer (mặc định 0 = lấy ngay). Chưa có xe nâng của Module 2 chạy cắt ngang lối đi.',
        'Ngày 1 bắt đầu khi dock trống nên không dùng để chấm ĐẠT/KHÔNG ĐẠT; xe đến cuối ca được dỡ ở đầu ca sau.',
        'Hiệu suất công nhân "có việc" gồm cả vai trò hỗ trợ: người rảnh tự sang hỗ trợ xe khác, nên con số này luôn cao.',
        '"Chờ" của công nhân chỉ tính lúc có pallet xong nhưng chưa có ô buffer hoặc chưa được qua lối đi.',
        'Không mô phỏng: sự cố thiết bị, nghỉ giữa ca, xe đến trễ/sớm, hàng hư hỏng, chiều dài hàng chờ xe ngoài cổng.',
        '',
        'ĐỀ XUẤT BỔ SUNG CHO BÁO CÁO LÃNH ĐẠO (chưa chạy trong bản này):',
        '1. Công suất tối đa: tăng dần số xe/ca tới khi xe tồn cuối ca tăng dần → hệ số dự phòng so với 60 xe/ca.',
        '2. Số công nhân tối thiểu: chạy 5, 6, 7, 8 công nhân để thấy điểm gãy.',
        '3. Giờ cao điểm: xe đến dồn (ví dụ 40% xe trong 2 giờ đầu ca) thay cho đến đều.',
        '4. Ghép với Module 2 và 3: dùng thời gian giữ pallet thực tế để kiểm tra 8 ô buffer có đủ hay không.',
    ]:
        if t.startswith('ĐỀ XUẤT'):
            s.text(t, bold=True)
        else:
            s.para(t)
