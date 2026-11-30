"""Excel report of Module 2 - Kho tự động. Same layout as the Docking report:
input -> output -> plan -> fulfilment -> verdict, then the performance of every resource."""
import math
import sys
from datetime import datetime
from pathlib import Path

from openpyxl import Workbook
from openpyxl.chart import BarChart, LineChart, Reference

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from report_common import save_workbook, BAD, INFO, OK, WRAP, Sheet, hms  # noqa: E402
import ten_khu as TK  # noqa: E402

PCT = '0.0'
KBX = TK.KHU_U2.lower()     # khu bóc thùng sau xuất kho tự động (trước là Zone 05 + U2)


def allowance(cycle_stats, interval_s):
    """Units that cannot be finished inside the period even with free capacity: the ones arriving within the
    fastest cycle time before the period ends, plus one in progress."""
    return int(math.ceil(cycle_stats['min'] * 60 / interval_s)) + 1 if cycle_stats['n'] else 1


def trend_ok(values):
    """Backlog at shift end must not keep growing: mean of the second half <= mean of the first half + 1."""
    steady = values[1:] if len(values) > 1 else values
    half = max(1, len(steady) // 2)
    first, second = sum(steady[:half]) / half, sum(steady[-half:]) / half
    return second <= first + 1, first, second, max(steady)


def evaluate(r):
    p, plan, tg, n, S = r['thong_so'], r['ke_hoach_ca'], r['tong'], r['so_ngay'], r['thong_so']['cycle_duration_s']
    cyc = r['chu_ky_phut']
    rows = []
    a_in = allowance(cyc['nhap_buffer_den_cat'], (S - float(p.get('last_order_before_end_s') or 0)) / plan['nhap'])
    need = plan['nhap'] * n
    rows.append({'chi_tieu': 'Nhập kho: pallet từ buffer đã cất vào kệ',
                 'cach_tinh': f'Pallet cất xong trong {n} ca. ĐẠT khi ≥ {need - a_in:,} (kế hoạch trừ {a_in} pallet đến sát cuối kỳ)',
                 'ke_hoach': need, 'thuc_te': tg['nhap_cat'], 'dap_ung': tg['nhap_cat'] / need,
                 'ket_qua': OK if tg['nhap_cat'] >= need - a_in else BAD})
    a_out = allowance(cyc['xuat_lenh_den_cong'], (S - float(p.get('last_order_before_end_s') or 0)) / plan['xuat'])
    need = plan['xuat'] * n
    rows.append({'chi_tieu': 'Xuất kho: lệnh xuất đã ra cổng tầng (bóc hết + xuất tạm)',
                 'cach_tinh': f'Pallet ra cổng trong {n} ca. ĐẠT khi ≥ {need - a_out:,} (kế hoạch trừ {a_out} lệnh đặt sát cuối kỳ)',
                 'ke_hoach': need, 'thuc_te': tg['xuat_ra_cong'], 'dap_ung': tg['xuat_ra_cong'] / need,
                 'ket_qua': OK if tg['xuat_ra_cong'] >= need - a_out else BAD})
    started = tg['hoan_bat_dau']
    # Returns are irregular (partial ones follow the outbound orders), so the allowance is the number of returns that
    # started within one P95 return cycle before the end of the period: they cannot be stored in time.
    p95_s = cyc['hoan_cong_den_cat']['p95'] * 60
    period = r['ky_danh_gia_s']
    a_ret = sum(1 for x in r['hoan'] if period - p95_s <= x['start_s'] < period)
    rows.append({'chi_tieu': 'Hoàn kho: pallet hoàn (xuất tạm) đã cất lại vào kệ',
                 'cach_tinh': f'So với số pallet hoàn đã được đưa về trong kỳ ({started}). ĐẠT khi ≥ {max(0, started - a_ret):,} '
                              f'(trừ {a_ret} pallet bắt đầu trong {p95_s / 60:.0f} phút cuối kỳ = chu trình hoàn P95)',
                 'ke_hoach': started, 'thuc_te': tg['hoan_cat'], 'dap_ung': tg['hoan_cat'] / started if started else None,
                 'ket_qua': OK if tg['hoan_cat'] >= started - a_ret else BAD})
    for key, name, how in [('nhap_ton_cuoi_ca', 'Pallet nhập tồn cuối ca không tăng dần', 'Pallet đã đến buffer (hoặc đang chờ ô) nhưng chưa cất xong lúc hết ca'),
                           ('xuat_ton_cuoi_ca', 'Lệnh xuất tồn cuối ca không tăng dần', 'Lệnh đã đặt nhưng pallet chưa ra cổng lúc hết ca')]:
        ok, first, second, mx = trend_ok([d[key] for d in r['ngay']])
        rows.append({'chi_tieu': name, 'cach_tinh': f'{how}. So TB nửa sau với nửa đầu các ngày ổn định',
                     'ke_hoach': f'≤ {first + 1:.1f}', 'thuc_te': f'nửa sau {second:.1f} (max {mx})', 'dap_ung': None,
                     'ket_qua': OK if ok else BAD})
    wait = cyc['nhap_cho_o_buffer']
    rows.append({'chi_tieu': 'Docking phải chờ ô buffer trống', 'cach_tinh': 'Pallet đến nhưng 8 ô đều có pallet chưa được xe nâng lấy',
                 'ke_hoach': '—', 'thuc_te': f"TB {hms(wait['tb'])}, max {hms(wait['max'])}", 'dap_ung': None, 'ket_qua': INFO})
    return rows


def export(r, out_dir):
    out_dir = Path(out_dir)
    wb = Workbook()
    _overview(wb.active, r)
    _days(wb.create_sheet('Theo_Ngay'), r)
    _hours(wb.create_sheet('Theo_Gio'), r)
    _equipment(wb.create_sheet('Thiet_Bi'), r)
    _inbound(wb.create_sheet('Nhap_Chi_Tiet'), r)
    _outbound(wb.create_sheet('Xuat_Chi_Tiet'), r)
    _returns(wb.create_sheet('Hoan_Chi_Tiet'), r)
    _assumptions(wb.create_sheet('Gia_Dinh_Gioi_Han'), r)
    path = out_dir / f"Bao_Cao_Kho_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
    save_workbook(wb, path)
    try:
        save_workbook(wb, out_dir / 'Bao_Cao_Kho_Moi_Nhat.xlsx')
    except PermissionError:
        print('Cảnh báo: Bao_Cao_Kho_Moi_Nhat.xlsx đang mở trong Excel nên chưa cập nhật; xem file có dấu thời gian.', flush=True)
    return path


def _overview(ws, r):
    ws.title = 'Tong_Quan'
    p, plan, tb, n = r['thong_so'], r['ke_hoach_ca'], r['thiet_bi'], r['so_ngay']
    shift_h = p['cycle_duration_s'] / 3600
    s = Sheet(ws, [34, 46, 16, 16, 14, 13, 14, 58])
    s.title('BÁO CÁO MODULE 2 — KHO TỰ ĐỘNG',
            f'Xe nâng người lái nhập hàng từ buffer vào kho, xuất kho ra cổng 4 tầng và hoàn pallet lại kho. Kỳ đánh giá: '
            f'{n} ca × {shift_h:g} giờ. Xuất lúc {r["thoi_diem_xuat"]}. Thời gian máy chạy: {r["wall_s"] / 60:.0f} phút.')

    s.section('A. THÔNG SỐ ĐẦU VÀO', 8)
    s.header(['Nhóm', 'Thông số', 'Giá trị', 'Đơn vị', 'Ghi chú'])
    for row in [
        ('Thời gian', 'Số ca mô phỏng', n, 'ca', '1 ca/ngày, các ca chạy nối tiếp; mỗi đầu ca thiết bị đã sạc đầy'),
        ('Thời gian', 'Thời gian vận hành 1 ca', shift_h, 'giờ', ''),
        ('Đầu vào', 'Pallet đến buffer nhập kho / ca', plan['nhap'], 'pallet', f"Đầu ra Module 1 (chẵn + lẻ >10). Đến đều, cách {(p['cycle_duration_s'] - float(p.get('last_order_before_end_s') or 0)) / plan['nhap']:.0f} giây, trong ca trừ {float(p.get('last_order_before_end_s') or 0) / 60:.0f} phút cuối"),
        ('Đầu vào', 'Pallet xuất kho / ca', plan['xuat'], 'pallet', f"Gồm {plan['xuat_het']} pallet bóc hết + {plan['xuat_tam']} pallet "
         f"xuất tạm (sẽ hoàn lại kho). Đặt đều, dừng {float(p.get('last_order_before_end_s') or 0) / 60:.0f} phút trước khi hết ca"),
        ('Đầu vào', 'Pallet hoàn lại kho / ca', plan['hoan'], 'pallet', f"{plan['xuat_tam']} pallet xuất tạm quay về (nằm trong số xuất)"),
        ('Đầu vào', 'Xuất tạm: thùng khu bóc thùng lấy / thùng trên pallet', f"{p['z05_partial_unpack_cartons']} / {p['z05_cartons_per_pallet']}", 'thùng', 'Phần còn lại hoàn kho'),
        ('Đầu vào', 'Tồn kho đầu kỳ', p['initial_stock_pallets'], 'pallet', 'Lệnh xuất lấy pallet cũ nhất trước (vào trước ra trước)'),
        ('Thiết bị', 'Xe nâng người lái', tb['xe_nang'], 'xe', 'Theo vị trí đỗ trên CAD'),
        ('Thiết bị', 'Ô buffer nhập kho', tb['o_buffer'], 'ô', 'Bàn giao từ Module 1'),
        ('Thiết bị', 'Thang nâng nhập / xuất', f"{tb['thang_nhap']} / {tb['thang_xuat']}", 'thang', f"Thang xuất phục vụ {tb['tang_xuat']} tầng xuất"),
        ('Thiết bị', 'Shuttle 4 chiều', tb['shuttle'], 'xe', f"9 xe chính (1 xe/tầng) + 1 dự phòng; {tb['tang_kho']} tầng kệ, {tb['o_ke_moi_tang']:,} ô/tầng"),
        ('Thông số', 'Vận tốc xe nâng / shuttle / thang', f"{p['agv_speed']:g} / {p['shuttle_speed']:g} / {p['lift_speed']:g}", 'm/s', 'Chuyển động S-curve có giới hạn gia tốc và jerk'),
        ('Thông số', 'Shuttle: định vị / đổi hướng / nâng mâm', f"{p['shuttle_positioning_s']:g} / {p['shuttle_turn_s']:g} / {p['shuttle_lift_s']:g}", 'giây', ''),
        ('Thông số', 'Thang dừng ổn định trước khi chuyển pallet', p['lift_settle_s'], 'giây', ''),
        ('Thông số', 'Shuttle chạy liên tục / sạc', f"{p['shuttle_continuous_hours']:g} / {p['shuttle_charge_hours']:g}", 'giờ', 'Khi shuttle đi sạc, xe dự phòng thay'),
        ('Khâu sau', f'{TK.U2}: kéo pallet khỏi cổng', p['gate_clear_s'], 'giây', 'Module 4. Cổng bận đến khi pallet được kéo đi'),
        ('Khâu sau', f'{TK.U2}: hạ thùng pallet xuất tạm trước khi hoàn', p['partial_return_after_s'], 'giây', 'Module 4'),
        ('Khâu sau', 'Kéo pallet hoàn ra chỗ chờ / đẩy vào cổng', f"{p['return_stage_s']:g} / {p['return_push_s']:g}", 'giây', 'Module 4. Lúc đẩy vào cổng đang giữ cổng và thang xuất'),
    ]:
        s.line(row, fmt={3: 'General'})
    s.gap()

    rows = evaluate(r)
    s.section('B. ĐẦU RA SO VỚI YÊU CẦU', 8)
    s.note(f'Chỉ đếm việc xong trong {n} ca. Việc bắt đầu sát cuối kỳ không thể xong trong kỳ nên được trừ khỏi ngưỡng ĐẠT; '
           'cột Đáp ứng luôn so với kế hoạch đầy đủ.')
    s.header(['Chỉ tiêu', 'Cách tính', 'Kế hoạch', 'Thực tế', 'Đáp ứng', '', '', 'Đánh giá'])
    for e in rows:
        s.line([e['chi_tieu'], e['cach_tinh'], e['ke_hoach'], e['thuc_te'], e['dap_ung'], '', '', e['ket_qua']],
               fmt={3: '#,##0', 4: '#,##0', 5: '0.0%'}, verdict_col=8)
    s.gap()

    tg, period_h = r['tong'], r['ky_danh_gia_s'] / 3600
    s.section('C. TẦN SUẤT ĐẦU VÀO / ĐẦU RA CỦA CÔNG ĐOẠN', 8)
    s.header(['Dòng hàng', 'Đầu vào', 'Tần suất vào / giờ', 'Tần suất ra / giờ', 'Nhịp ra TB (giây)', 'Ra / vào', '', 'Ghi chú'])
    for name, per_shift, got, note in [
            ('Nhập kho (buffer → kệ)', plan['nhap'], tg['nhap_cat'], 'Ra = pallet cất xong'),
            ('Xuất kho (kệ → cổng tầng)', plan['xuat'], tg['xuat_ra_cong'], f"Bóc hết {tg['xuat_het']}, xuất tạm {tg['xuat_tam']}"),
            ('Hoàn kho (cổng → kệ)', plan['hoan'], tg['hoan_cat'], f"Xuất tạm {tg['hoan_tam']}")]:
        rin, rout = per_shift / shift_h, got / period_h
        s.line([name, f'{per_shift:,} pallet/ca', rin, rout, 3600 / rout if rout else None, rout / rin if rin else None, '', note],
               fmt={3: '0.00', 4: '0.00', 5: '0.0', 6: '0.0%'})
    total_moves = tg['nhap_cat'] + tg['xuat_ra_cong'] + tg['hoan_cat']
    s.line(['Tổng lượt shuttle (nhập + xuất + hoàn)', f"{plan['nhap'] + plan['xuat'] + plan['hoan']:,} lượt/ca",
            (plan['nhap'] + plan['xuat'] + plan['hoan']) / shift_h, total_moves / period_h, None, None, '', 'Tải chung của shuttle và thang'],
           fmt={3: '0.00', 4: '0.00'})
    s.gap()

    s.section('D. HIỆU SUẤT ĐỐI TƯỢNG', 8)
    s.header(['Đối tượng', 'Cách đọc', 'Số lượng', 'Làm việc', 'Bị chặn', 'Chờ', 'Rảnh', 'Ghi chú'])
    standby = next((x for x in r['shuttle'] if x['id'] == 'shuttle_9'), None)
    for name, how, qty, st, note in [
            ('Xe nâng người lái', 'Đang chạy chở / về; chờ = có lệnh nhưng đợi lối, thang, cổng', tb['xe_nang'], r['tb_xe_nang'],
             f"{sum(x['chuyen'] for x in r['xe_nang']):,} chuyến"),
            ('Shuttle chính (TB 9 xe)', 'Đang chạy; chờ = có lệnh nhưng đợi thang / bàn đệm', 9, r['tb_shuttle_chinh'],
             f"Xe dự phòng làm việc {standby['lam_viec']:.1f}%" if standby else ''),
            ('Thang nhập (TB)', 'Bị chặn: bàn đệm tầng đích còn đầy, chưa nâng được. Chờ: đợi xe nâng đặt pallet', tb['thang_nhap'], r['tb_thang_nhap'], ''),
            ('Thang xuất (TB)', 'Gồm lượt xuất và hoàn. Bị chặn: đang giữ pallet, ô góc chưa trống. Chờ: pallet ở bàn đệm, thang chưa tới', tb['thang_xuat'], r['tb_thang_xuat'], '')]:
        s.line([name, how, qty, st['lam_viec'] / 100, st['chan'] / 100 if 'chan' in st else None, st['cho'] / 100, st['ranh'] / 100, note],
               fmt={4: '0.0%', 5: '0.0%', 6: '0.0%', 7: '0.0%'})
    b = r['buffer']
    s.line(['Ô buffer nhập kho', 'Số ô có pallet: TB / lớn nhất', tb['o_buffer'], b['tb'] / tb['o_buffer'], None, None, 1 - b['tb'] / tb['o_buffer'],
            f"TB {b['tb']:.2f} ô, lớn nhất {b['max']}/{tb['o_buffer']}; pallet chờ ô lớn nhất {b['pallet_cho_o_max']}"], fmt={4: '0.0%', 7: '0.0%'})
    k = r['ton_kho']
    s.line(['Tồn kho', 'Pallet trên kệ: đầu / cuối / lớn nhất / nhỏ nhất', None, None, None, None, '',
            f"{k['dau']:,} / {k['cuoi']:,} / {k['max']:,} / {k['min']:,}. Sức chứa {tb['o_ke_moi_tang'] * tb['tang_kho']:,} ô"])
    s.gap()

    s.section('E. THỜI GIAN CHU TRÌNH', 8)
    s.header(['Chỉ tiêu', 'Cách tính', 'Trung bình', 'P95', 'Lớn nhất', 'Nhỏ nhất', '', 'Ghi chú'])
    cyc = r['chu_ky_phut']
    for key, name, how in [('nhap_cho_o_buffer', 'Pallet chờ ô buffer trống', 'Đến từ Docking → được đặt vào ô'),
                           ('nhap_cho_xe_nang', 'Pallet chờ xe nâng', 'Đặt vào ô → xe nâng nhấc lên'),
                           ('nhap_cho_thang', 'Pallet nhập chờ thang', 'Xe nâng tới cổng → thang đã xuống, sẵn sàng nhận'),
                           ('xuat_cho_thang', 'Pallet xuất chờ thang', 'Pallet đã ở bàn đệm → bắt đầu vào cabin thang'),
                           ('nhap_buffer_den_cat', 'Chu trình nhập kho', 'Đặt vào ô → cất xong vào kệ'),
                           ('xuat_lenh_den_shuttle', 'Lệnh xuất chờ shuttle', 'Đặt lệnh → shuttle bắt đầu lấy'),
                           ('xuat_lenh_den_cong', 'Chu trình xuất kho', 'Đặt lệnh → pallet ra cổng tầng'),
                           ('hoan_cong_den_cat', 'Chu trình hoàn kho', 'Khu bóc thùng bắt đầu đưa về → cất xong vào kệ')]:
        st = cyc[key]
        s.line([name, how, hms(st['tb']), hms(st['p95']), hms(st['max']), hms(st['min']), '', f"{st['n']:,} lượt"])
    s.gap()

    s.section('F. KẾT LUẬN', 8)
    verdict = all(e['ket_qua'] != BAD for e in rows)
    s.text(f"{'ĐẠT' if verdict else 'KHÔNG ĐẠT'}: kho tự động {'xử lý kịp' if verdict else 'không xử lý kịp'} "
           f"{plan['nhap']} pallet nhập, {plan['xuat']} lệnh xuất và {plan['hoan']} pallet hoàn mỗi ca.",
           bold=True, color='006100' if verdict else '9C0006')
    res = [('Xe nâng', r['tb_xe_nang']), ('Shuttle chính', r['tb_shuttle_chinh']),
           ('Thang nhập', r['tb_thang_nhap']), ('Thang xuất', r['tb_thang_xuat'])]
    busy = lambda st: st['lam_viec'] + st.get('chan', 0.0)  # noqa: E731
    res.sort(key=lambda x: -busy(x[1]))
    s.text(f"Mức bận (làm việc + bị chặn) cao nhất: {res[0][0]} {busy(res[0][1]):.1f}%, tiếp theo {res[1][0]} {busy(res[1][1]):.1f}%.")
    s.text(f"Chu trình nhập TB {hms(cyc['nhap_buffer_den_cat']['tb'])}, xuất TB {hms(cyc['xuat_lenh_den_cong']['tb'])}, "
           f"hoàn TB {hms(cyc['hoan_cong_den_cat']['tb'])}.")
    if any(r['loi'].values()):
        s.text(f"Có lỗi thiết bị trong kỳ: shuttle {r['loi']['shuttle']}, thang {r['loi']['thang']}, xe nâng {r['loi']['xe_nang']}.", color='9C0006')
    s.text('Kết quả giả định Module 1 giao pallet đều và Module 4 kéo pallet khỏi cổng sau thời gian cố định. Khi ghép module cần dùng số thực tế.')
    ws.freeze_panes = 'A4'


def _days(ws, r):
    s = Sheet(ws, [8, 11, 11, 11, 12, 11, 11, 11, 12, 12, 12, 13, 13])
    s.title('KẾT QUẢ THEO NGÀY', 'Mỗi dòng là 1 ca, tính trong cửa sổ thời gian của ca.')
    s.header(['Ngày', 'Nhập đến', 'Nhập cất xong', 'Lệnh xuất', 'Xuất ra cổng', 'Bóc hết', 'Xuất tạm', 'Hoàn cất xong',
              'Nhập tồn cuối ca', 'Lệnh tồn cuối ca', 'Tồn kho cuối ca', 'Chu trình nhập TB (phút)', 'Chu trình xuất TB (phút)'])
    first = s.row
    for d in r['ngay']:
        s.line([d['ngay'], d['nhap_den'], d['nhap_cat'], d['xuat_lenh'], d['xuat_ra_cong'], d['xuat_het'], d['xuat_tam'], d['hoan_cat'],
                d['nhap_ton_cuoi_ca'], d['xuat_ton_cuoi_ca'], d['ton_cuoi_ca'], d['nhap_chu_ky_phut']['tb'], d['xuat_chu_ky_phut']['tb']],
               fmt={12: '0.0', 13: '0.0'})
    last = s.row - 1
    ch = BarChart()
    ch.title = 'Nhập / xuất / hoàn theo ngày'
    ch.y_axis.title = 'pallet'
    for col in (3, 5, 8):
        ch.add_data(Reference(ws, min_col=col, min_row=first - 1, max_row=last), titles_from_data=True)
    ch.set_categories(Reference(ws, min_col=1, min_row=first, max_row=last))
    ch.height, ch.width = 8, 18
    ws.add_chart(ch, f'B{s.row + 2}')


def _hours(ws, r):
    s = Sheet(ws, [8, 8, 10, 10, 12, 11, 12, 12, 12, 12, 12, 12])
    shift_h = int(r['thong_so']['cycle_duration_s'] // 3600)
    s.title('KẾT QUẢ THEO GIỜ', 'Phần 1: trung bình theo giờ trong ca (bỏ ngày 1). Phần 2: từng giờ của cả kỳ.')
    steady = {d['ngay'] for d in (r['ngay'][1:] if len(r['ngay']) > 1 else r['ngay'])}
    s.section('1. TRUNG BÌNH THEO GIỜ TRONG CA', 10)
    cols = ['nhap_den', 'nhap_cat', 'xuat_lenh', 'xuat_ra_cong', 'hoan_cat', 'ton_kho_tb', 'o_buffer_tb', 'pallet_cho_o_tb', 'lenh_cho_tb']
    s.header(['Giờ trong ca', 'Nhập đến', 'Nhập cất', 'Lệnh xuất', 'Xuất ra cổng', 'Hoàn cất', 'Tồn kho TB', 'Ô buffer có hàng TB',
              'Pallet chờ ô TB', 'Lệnh chờ TB'])
    first = s.row
    for hh in range(1, shift_h + 1):
        rows = [h for h in r['gio'] if h['gio_trong_ca'] == hh and h['ngay'] in steady]
        nrow = max(1, len(rows))
        s.line([hh] + [sum(x[c] for x in rows) / nrow for c in cols], fmt={k: '0.0' for k in range(2, 11)})
    last = s.row - 1
    ch = LineChart()
    ch.title = 'Nhập / xuất / hoàn theo giờ trong ca'
    ch.y_axis.title = 'pallet / giờ'
    for col in (3, 5, 6):
        ch.add_data(Reference(ws, min_col=col, min_row=first - 1, max_row=last), titles_from_data=True)
    ch.set_categories(Reference(ws, min_col=1, min_row=first, max_row=last))
    ch.height, ch.width = 8, 16
    ws.add_chart(ch, f'L{first - 1}')
    s.gap()
    s.section('2. TỪNG GIỜ', 10)
    s.header(['Giờ', 'Ngày', 'Giờ trong ca', 'Nhập đến', 'Nhập cất', 'Lệnh xuất', 'Xuất ra cổng', 'Hoàn cất', 'Tồn kho TB',
              'Ô buffer có hàng TB', 'Pallet chờ ô TB', 'Lệnh chờ TB'])
    for h in r['gio']:
        s.line([h['gio'], h['ngay'], h['gio_trong_ca']] + [h[c] for c in cols], fmt={k: '0.0' for k in range(9, 13)})


def _equipment(ws, r):
    s = Sheet(ws, [14, 14, 10, 10, 10, 14, 12, 12, 12, 12, 26])
    s.title('HIỆU SUẤT THIẾT BỊ', 'Làm việc + Bị chặn (chỉ thang) + Chờ + Rảnh = 100% thời gian kỳ đánh giá.')
    s.section('1. SHUTTLE', 11)
    s.header(['Shuttle', 'Tầng', 'Nhập', 'Xuất', 'Hoàn', 'Quãng đường (m)', 'Làm việc %', 'Chờ %', 'Rảnh %', 'Sạc (giờ)', 'Trạng thái cuối kỳ'])
    for x in r['shuttle']:
        lvl = x['tang']
        s.line([x['id'], 'Dự phòng' if x['id'] == 'shuttle_9' else (f'T{lvl + 1}' if isinstance(lvl, int) else lvl), x['nhap'], x['xuat'], x['hoan'],
                x['quang_duong_m'], x['lam_viec'], x['cho'], x['ranh'], x['sac_gio'], x['trang_thai']],
               fmt={6: '#,##0', 7: PCT, 8: PCT, 9: PCT, 10: '0.0'})
    s.gap()
    s.section('2. THANG NÂNG', 11)
    s.header(['Thang', 'Loại', 'Nhập', 'Xuất', 'Hoàn', 'Quãng đường (m)', 'Làm việc %', 'Bị chặn %', 'Chờ %', 'Rảnh %'])
    for x in r['thang']:
        s.line([x['id'], x['loai'], x['nhap'], x['xuat'], x['hoan'], x['quang_duong_m'], x['lam_viec'], x['chan'], x['cho'], x['ranh']],
               fmt={6: '#,##0', 7: PCT, 8: PCT, 9: PCT, 10: PCT})
    s.gap()
    s.section('3. XE NÂNG NGƯỜI LÁI', 11)
    s.header(['Xe', '', 'Chuyến', '', '', 'Quãng đường (m)', 'Làm việc %', 'Chờ %', 'Rảnh %', 'Sạc (giờ)'])
    for x in r['xe_nang']:
        s.line([x['id'], '', x['chuyen'], '', '', x['quang_duong_m'], x['lam_viec'], x['cho'], x['ranh'], x['sac_gio']],
               fmt={6: '#,##0', 7: PCT, 8: PCT, 9: PCT, 10: '0.0'})


def _hours_of(t):
    return t / 3600 if t is not None else None


def _inbound(ws, r):
    s = Sheet(ws, [9, 13, 13, 8, 13, 13, 13, 13])
    s.title('CHI TIẾT NHẬP KHO', 'Mốc thời gian tính bằng giờ từ đầu kỳ.')
    s.header(['Pallet', 'Đến (giờ)', 'Vào ô (giờ)', 'Ô', 'Xe nâng nhấc (giờ)', 'Cất xong (giờ)', 'Chờ ô (phút)', 'Chu trình (phút)'])
    for x in r['nhap']:
        placed, stored = x.get('placed_s'), x.get('stored_s')
        s.line([x['id'] + 1, _hours_of(x['arrival_s']), _hours_of(placed), x.get('bay'), _hours_of(x.get('picked_s')), _hours_of(stored),
                (placed - x['arrival_s']) / 60 if placed is not None else None,
                (stored - placed) / 60 if stored is not None and placed is not None else None],
               fmt={2: '0.000', 3: '0.000', 5: '0.000', 6: '0.000', 7: '0.0', 8: '0.0'})
    ws.freeze_panes = 'A5'


def _outbound(ws, r):
    s = Sheet(ws, [9, 11, 13, 13, 13, 13, 14])
    s.title('CHI TIẾT XUẤT KHO', 'Mốc thời gian tính bằng giờ từ đầu kỳ.')
    s.header(['Lệnh', 'Loại', 'Đặt lệnh (giờ)', 'Shuttle lấy (giờ)', 'Ra cổng (giờ)', 'Rời cổng (giờ)', 'Chu trình (phút)'])
    for x in r['xuat']:
        gate = x.get('gate_s')
        s.line([x['request'] + 1, 'Xuất tạm' if x['partial'] else 'Bóc hết', _hours_of(x['t']), _hours_of(x.get('dispatch_s')),
                _hours_of(gate), _hours_of(x.get('cleared_s')), (gate - x['t']) / 60 if gate is not None else None],
               fmt={3: '0.000', 4: '0.000', 5: '0.000', 6: '0.000', 7: '0.0'})
    ws.freeze_panes = 'A5'


def _returns(ws, r):
    s = Sheet(ws, [12, 14, 9, 14, 14, 14])
    s.title('CHI TIẾT HOÀN KHO', f'Bắt đầu = {KBX} bắt đầu đưa pallet về cổng.')
    s.header(['Pallet', 'Loại', 'Thùng', 'Bắt đầu (giờ)', 'Cất xong (giờ)', 'Chu trình (phút)'])
    for x in sorted(r['hoan'], key=lambda v: v['start_s']):
        st = x.get('stored_s')
        s.line([x['job'], 'Xuất tạm', x.get('cartons'), _hours_of(x['start_s']), _hours_of(st),
                (st - x['start_s']) / 60 if st is not None else None], fmt={4: '0.000', 5: '0.000', 6: '0.0'})
    ws.freeze_panes = 'A5'


def _assumptions(ws, r):
    s = Sheet(ws, [118])
    s.title('GIẢ ĐỊNH, GIỚI HẠN VÀ CÁCH ĐỌC', 'Quy tắc đầy đủ: modules/kho_tu_dong/QUY_TAC_KHO.md')
    for t in [
        'Logic kho chạy bằng chính code của mô hình toàn nhà máy (controller.py): tuyến xe nâng, khoá lối đi, thang, ray shuttle, '
        f'sạc pin. Module chỉ thay hai đầu bàn giao: Module 1 (giao pallet vào ô buffer) và Module 4 ({KBX}).',
        'Đầu vào đều: pallet nhập và lệnh xuất được rải đều từ đầu ca tới mốc đơn cuối (last_order_before_end_s).',
        'Lệnh xuất lấy pallet theo thứ tự vào trước ra trước (tồn đầu kỳ trước, pallet mới nhập sau).',
        f'Khâu sau ({KBX}) không giới hạn số vị trí bóc; chỉ có thời gian kéo pallet khỏi cổng, nên cổng chỉ bận trong thời gian đó.',
        'Xuất tạm: khu bóc thùng lấy một phần thùng rồi đưa pallet dư về cổng; pallet dư đi ngược thang xuất và shuttle vào kệ.',
        'Số xe nâng, shuttle, thang và vị trí ô buffer theo CAD; muốn thử số lượng khác cần thêm vị trí trên layout.',
        'Thời gian chuyển động lấy theo bước tính 0,1 giây (step_dt), sai số < 0,1 giây mỗi chuyển động.',
        'Không mô phỏng: sự cố thiết bị ngẫu nhiên, bảo trì, giới hạn nhiệt độ/hàng đặc biệt, kiểm kê.',
        '',
        'ĐỀ XUẤT BỔ SUNG CHO BÁO CÁO LÃNH ĐẠO (chưa chạy trong bản này):',
        '1. Công suất tối đa: tăng dần số lệnh xuất / pallet nhập tới khi lệnh tồn cuối ca tăng dần → hệ số dự phòng.',
        '2. N-1: 1 shuttle hoặc 1 thang nghỉ cả ca (bảo trì) — còn đạt không.',
        '3. Giờ cao điểm: lệnh xuất dồn đầu ca thay cho rải đều.',
        '4. Mục tiêu tồn kho và hệ số lấp đầy kệ theo kế hoạch kinh doanh.',
    ]:
        s.text(t, bold=True) if t.startswith('ĐỀ XUẤT') else s.para(t)
