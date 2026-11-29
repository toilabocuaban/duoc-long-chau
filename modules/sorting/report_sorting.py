"""Excel report of Module 3 - Sorting. Same layout as the Docking / Kho reports:
input -> output -> plan -> fulfilment -> verdict, then the performance of every resource."""
import json
import math
import sys
from datetime import datetime
from pathlib import Path

from openpyxl import Workbook
from openpyxl.chart import BarChart, LineChart, Reference

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from report_common import BAD, INFO, OK, WRAP, Sheet, hms  # noqa: E402

PCT = '0.0'
SWEEP_FILE = 'nang_luc_sorting.json'


def trend_ok(values):
    """Backlog at shift end must not keep growing: mean of the second half <= mean of the first half + 1."""
    steady = values[1:] if len(values) > 1 else values
    half = max(1, len(steady) // 2)
    first, second = sum(steady[:half]) / half, sum(steady[-half:]) / half
    return second <= first + 1, first, second, max(steady)


def evaluate(r):
    p, plan, tg, n, period = r['thong_so'], r['ke_hoach_ca'], r['tong'], r['so_ngay'], r['ky_danh_gia_s']
    cyc = r['chu_ky_phut']
    rows = []
    # Pallets that cannot be emptied in time even with free people: those arriving within the fastest pallet cycle
    # (arrival -> empty) before the end, plus one in progress. (The longest cycle would grow with overload and hide it.)
    p_cycle = cyc['pallet_den_het']['min'] * 60
    late = [x for x in r['pallet'] if period - p_cycle <= x['arrival_s'] < period]
    need = plan['pallet'] * n
    a_pal = len(late) + 1
    rows.append({'chi_tieu': 'Pallet lẻ đã bốc hết lên băng',
                 'cach_tinh': f'Pallet bốc xong trong {n} ca. ĐẠT khi ≥ {need - a_pal:,} (kế hoạch trừ {a_pal} pallet đến trong '
                              f'{p_cycle / 60:.1f} phút cuối kỳ = chu trình pallet nhanh nhất, + 1 pallet đang bốc)',
                 'ke_hoach': need, 'thuc_te': tg['pallet_het'], 'dap_ung': tg['pallet_het'] / need,
                 'ket_qua': OK if tg['pallet_het'] >= need - a_pal else BAD})
    # Cartons reaching a floor: plan cartons minus those of the late pallets and those still on the belts at the end.
    need = r['ke_hoach_thung_ky']
    transit = r['van_chuyen_s']['max']
    a_ct = sum(x['cartons'] for x in late) + max((x['cartons'] for x in r['pallet']), default=0)
    a_ct += int(math.ceil(transit * r['tong']['thung_len_bang'] / period)) + 1
    rows.append({'chi_tieu': 'Thùng lẻ đã đến đầu nhánh sorting các tầng',
                 'cach_tinh': f'Thùng đến tầng trong {n} ca (cả thùng gom hoàn). ĐẠT khi ≥ {need - a_ct:,} (trừ thùng của pallet sát '
                              f'cuối kỳ và thùng còn trên băng, tối đa {transit:.0f} giây vận chuyển)',
                 'ke_hoach': need, 'thuc_te': tg['thung_den_tang'], 'dap_ung': tg['thung_den_tang'] / need,
                 'ket_qua': OK if tg['thung_den_tang'] >= need - a_ct else BAD})
    ok, first, second, mx = trend_ok([d['pallet_ton_cuoi_ca'] for d in r['ngay']])
    rows.append({'chi_tieu': 'Pallet tồn cuối ca không tăng dần',
                 'cach_tinh': 'Pallet đã đến (hoặc đang chờ vị trí) nhưng chưa bốc hết lúc hết ca. So TB nửa sau với nửa đầu các ngày ổn định',
                 'ke_hoach': f'≤ {first + 1:.1f}', 'thuc_te': f'nửa sau {second:.1f} (max {mx})', 'dap_ung': None,
                 'ket_qua': OK if ok else BAD})
    w = cyc['pallet_cho_vi_tri']
    rows.append({'chi_tieu': 'Docking phải chờ vị trí cấp băng trống',
                 'cach_tinh': f"Pallet đến nhưng {r['thiet_bi']['vi_tri']} vị trí đều còn pallet chưa bốc hết",
                 'ke_hoach': '—', 'thuc_te': f"TB {hms(w['tb'])}, max {hms(w['max'])}", 'dap_ung': None, 'ket_qua': INFO})
    bt = r['bang_tai']
    rows.append({'chi_tieu': 'Khoảng cách thùng tại điểm nhập băng nghiêng',
                 'cach_tinh': f"Cặp thùng liền nhau cách < {bt['buoc_m']:g} m (2 công nhân đặt gần cùng lúc). Mô hình tổng chưa chặn va chạm thùng",
                 'ke_hoach': f"≥ {bt['buoc_m']:g} m", 'thuc_te': f"{bt['so_lan_duoi_buoc']:,}/{bt['so_cap']:,} cặp "
                                                            f"({bt['so_lan_duoi_buoc'] / max(1, bt['so_cap']):.1%})",
                 'dap_ung': None, 'ket_qua': INFO})
    return rows


def all_ok(r):
    return all(e['ket_qua'] != BAD for e in evaluate(r))


def export(r, out_dir):
    out_dir = Path(out_dir)
    sweep_path = out_dir / SWEEP_FILE
    sweep = json.loads(sweep_path.read_text(encoding='utf-8')) if sweep_path.exists() else None
    wb = Workbook()
    _overview(wb.active, r, sweep)
    _days(wb.create_sheet('Theo_Ngay'), r)
    _hours(wb.create_sheet('Theo_Gio'), r)
    _floors(wb.create_sheet('Theo_Tang_Nhanh'), r)
    _workers(wb.create_sheet('Cong_Nhan'), r)
    _pallets(wb.create_sheet('Pallet'), r)
    if sweep:
        _sweep(wb.create_sheet('Nang_Luc_Toi_Da'), r, sweep)
    _assumptions(wb.create_sheet('Gia_Dinh_Gioi_Han'), r)
    path = out_dir / f"Bao_Cao_Sorting_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
    wb.save(path)
    try:
        wb.save(out_dir / 'Bao_Cao_Sorting_Moi_Nhat.xlsx')
    except PermissionError:
        print('Cảnh báo: Bao_Cao_Sorting_Moi_Nhat.xlsx đang mở trong Excel nên chưa cập nhật; xem file có dấu thời gian.', flush=True)
    return path


def capacity_line(r, sweep):
    """Highest load of the sweep that still passes, as pallets/shift and as a multiple of the plan."""
    if not sweep:
        return None
    passed = [x for x in sweep['ket_qua'] if x['dat']]
    failed = [x for x in sweep['ket_qua'] if not x['dat']]
    best = max(passed, key=lambda x: x['pallet_ca'], default=None)
    first_fail = min((x for x in failed if not best or x['pallet_ca'] > best['pallet_ca']), key=lambda x: x['pallet_ca'], default=None)
    return best, first_fail


def _overview(ws, r, sweep):
    ws.title = 'Tong_Quan'
    p, plan, tb, n = r['thong_so'], r['ke_hoach_ca'], r['thiet_bi'], r['so_ngay']
    shift_h = p['cycle_duration_s'] / 3600
    s = Sheet(ws, [34, 46, 16, 16, 14, 13, 14, 58])
    s.title('BÁO CÁO MODULE 3 — SORTING',
            f'Công nhân tầng 1 bốc thùng từ pallet lẻ lên băng tải; băng tải và xoắn ốc đưa thùng đến 6 nhánh sorting của 4 tầng. '
            f'Kỳ đánh giá: {n} ca × {shift_h:g} giờ. Xuất lúc {r["thoi_diem_xuat"]}.')

    s.section('A. THÔNG SỐ ĐẦU VÀO', 8)
    s.header(['Nhóm', 'Thông số', 'Giá trị', 'Đơn vị', 'Ghi chú'])
    sizes = sorted({x['cartons'] for x in r['pallet']})
    for row in [
        ('Thời gian', 'Số ca mô phỏng', n, 'ca', '1 ca/ngày, các ca chạy nối tiếp'),
        ('Thời gian', 'Thời gian vận hành 1 ca', shift_h, 'giờ', ''),
        ('Đầu vào', 'Pallet lẻ < 10 thùng/SKU đến vị trí cấp băng / ca', plan['pallet'], 'pallet',
         f"Đầu ra Module 1. Đến đều, cách {p['cycle_duration_s'] / plan['pallet']:.0f} giây"),
        ('Đầu vào', 'Thùng / pallet', f'{sizes[0]}–{sizes[-1]}' if len(sizes) > 1 else sizes[0], 'thùng',
         'Theo kế hoạch xe tải của mô hình tổng' if not p.get('cartons_per_pallet') else 'Cố định'),
        ('Đầu vào', 'Thùng lẻ / ca (TB)', plan['thung_tb'], 'thùng', ''),
        ('Đầu vào', 'Tỉ lệ thùng gom hoàn kho', p['odd_return_ratio'], '', f"Không bóc tại U1; {p['odd_return_cartons_per_pallet']} thùng/pallet hoàn"),
        ('Đối tượng', 'Công nhân bốc thùng lên băng', tb['cong_nhan'], 'người', f"Vị trí theo CAD (tối đa {tb['cong_nhan_cad']})"),
        ('Thiết bị', 'Vị trí đặt pallet cấp băng', tb['vi_tri'], 'vị trí', f"Theo CAD (tối đa {tb['vi_tri_cad']}), dùng chung với Module 1"),
        ('Thiết bị', 'Tầng / nhánh sorting mỗi tầng', f"{tb['tang']} / {tb['nhanh_moi_tang']}", '', 'Thùng chia vòng tròn 4 tầng, trong tầng chia vòng tròn 6 nhánh'),
        ('Thông số', 'Chu kỳ bốc 1 thùng', '–'.join(f'{v:g}' for v in p['loose_unpack_s_range']), 'giây', 'Ngẫu nhiên đều, + thời gian đi sang pallet khác'),
        ('Thông số', 'Vận tốc đi bộ', '–'.join(f'{v:g}' for v in p['worker_walk_speed_range_mps']), 'm/s', ''),
        ('Thông số', 'Vận tốc băng tải thùng (cấu hình / hiệu dụng)', f"{p['carton_conveyor_speed']:g} / {r['bang_tai']['van_toc_hieu_dung']:.2f}", 'm/s',
         'Hiệu dụng = quãng đường / thời gian thực tế trong mô hình'),
        ('Thông số', 'Khoảng cách tối thiểu giữa 2 thùng', p['carton_belt_pitch_m'], 'm', f"Năng lực băng {r['bang_tai']['nang_luc_gio']:,.0f} thùng/giờ"),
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
    rin_c = plan['thung_tb'] / shift_h
    for name, unit_in, rin, got, note in [
            ('Pallet lẻ (vị trí → bốc hết)', f"{plan['pallet']:,} pallet/ca", plan['pallet'] / shift_h, tg['pallet_het'], 'Ra = pallet đã bốc hết thùng'),
            ('Thùng lên băng (tầng 1)', f"{plan['thung_tb']:,.0f} thùng/ca", rin_c, tg['thung_len_bang'], ''),
            ('Thùng đến đầu nhánh 4 tầng', f"{plan['thung_tb']:,.0f} thùng/ca", rin_c, tg['thung_den_tang'], 'Tổng 24 nhánh'),
            ('  trong đó: bàn giao U1 (Module 4)', '', rin_c * (1 - p['odd_return_ratio']), tg['thung_den_u1'], 'Thùng sẽ được bóc tại U1'),
            ('  trong đó: gom hoàn kho', '', rin_c * p['odd_return_ratio'], tg['thung_hoan'],
             f"≈ {tg['thung_hoan'] / p['odd_return_cartons_per_pallet'] / n:.1f} pallet hoàn/ca (đầu vào Module 2)")]:
        rout = got / period_h
        s.line([name, unit_in, rin, rout, 3600 / rout if rout else None, rout / rin if rin else None, '', note],
               fmt={3: '0.0', 4: '0.0', 5: '0.0', 6: '0.0%'})
    for f in r['theo_tang']:
        s.line([f"  Tầng {f['tang']}", '', rin_c / len(r['theo_tang']), f['thung'] / period_h, None, None, '',
                f"Đến U1 {f['den_u1'] / n:,.0f}/ca, gom hoàn {f['hoan'] / n:,.0f}/ca ({f['pallet_hoan'] / n:.1f} pallet/ca)"],
               fmt={3: '0.0', 4: '0.0'})
    s.gap()

    s.section('D. HIỆU SUẤT ĐỐI TƯỢNG', 8)
    s.header(['Đối tượng', 'Cách đọc', 'Số lượng', 'Làm việc', 'Chờ', 'Rảnh', '', 'Ghi chú'])
    ops = r['cong_nhan']
    cyc_s = [o['chu_ky_s'] for o in ops if o['chu_ky_s']]
    s.line(['Công nhân bốc thùng (TB)', 'Đang bốc / đi / đặt thùng; rảnh = không có pallet trên vị trí', len(ops),
            r['tb_cong_nhan'] / 100, 0.0, 1 - r['tb_cong_nhan'] / 100, '',
            f"{sum(o['thung'] for o in ops):,} thùng; chu kỳ thực TB {sum(cyc_s) / len(cyc_s):.2f} giây/thùng" if cyc_s else ''],
           fmt={4: '0.0%', 5: '0.0%', 6: '0.0%'})
    for o in ops:
        s.line([f"  {o['id']}", '', 1, o['lam_viec'] / 100, 0.0, o['ranh'] / 100, '',
                f"{o['thung']:,} thùng, {o['ho_tro_cheo']:,} lần bốc ở pallet không phải vị trí chính"], fmt={4: '0.0%', 5: '0.0%', 6: '0.0%'})
    v = r['vi_tri']
    s.line(['Vị trí cấp băng', 'Số vị trí có pallet: TB / lớn nhất', tb['vi_tri'], v['tb'] / tb['vi_tri'], None, 1 - v['tb'] / tb['vi_tri'], '',
            f"TB {v['tb']:.2f}, lớn nhất {v['max']}/{tb['vi_tri']}; pallet chờ vị trí lớn nhất {v['pallet_cho_max']}"], fmt={4: '0.0%', 6: '0.0%'})
    bt = r['bang_tai']
    util = tg['thung_len_bang'] / period_h / bt['nang_luc_gio']
    s.line(['Băng tải thùng (đoạn chung tầng 1)', 'Thùng/giờ so với năng lực băng (vận tốc ÷ khoảng cách thùng)', 1, util, None, 1 - util, '',
            f"{tg['thung_len_bang'] / period_h:,.0f} / {bt['nang_luc_gio']:,.0f} thùng/giờ; trên băng lúc đông nhất {v['thung_tren_bang_max']} thùng"],
           fmt={4: '0.0%', 6: '0.0%'})
    s.gap()

    s.section('E. THỜI GIAN CHU TRÌNH', 8)
    s.header(['Chỉ tiêu', 'Cách tính', 'Trung bình', 'P95', 'Lớn nhất', 'Nhỏ nhất', '', 'Ghi chú'])
    cyc = r['chu_ky_phut']
    for key, name, how in [('pallet_cho_vi_tri', 'Pallet chờ vị trí trống', 'Đến từ Docking → đặt vào vị trí'),
                           ('pallet_tren_vi_tri', 'Thời gian bốc hết 1 pallet', 'Đặt vào vị trí → thùng cuối lên băng'),
                           ('thung_cho_boc', 'Thùng chờ trên pallet', 'Pallet đặt vào vị trí → thùng đó lên băng')]:
        st = cyc[key]
        s.line([name, how, hms(st['tb']), hms(st['p95']), hms(st['max']), hms(st['min']), '', f"{st['n']:,} lượt"])
    for f in r['theo_tang']:
        st = f['van_chuyen_s']
        s.line([f"Vận chuyển thùng đến tầng {f['tang']}", 'Lên băng → đầu nhánh sorting', hms(st['tb'] / 60), hms(st['p95'] / 60),
                hms(st['max'] / 60), hms(st['min'] / 60), '', f"Quãng đường TB {f['quang_duong_m']:.0f} m"])
    s.gap()

    cap = capacity_line(r, sweep)
    if cap:
        best, fail = cap
        s.section('F. NĂNG LỰC TỐI ĐA (QUÉT TẢI)', 8)
        s.note(f"Chạy lại module với tải tăng dần ({sweep['so_ngay']} ca mỗi mức), cùng thiết bị và công nhân. Chi tiết: sheet Nang_Luc_Toi_Da.")
        if best:
            s.text(f"Đạt tới {best['pallet_ca']} pallet/ca (≈ {best['thung_ca']:,.0f} thùng/ca, {best['he_so']:.1f} lần kế hoạch); "
                   f"công nhân làm việc {best['cong_nhan_pct']:.0f}%."
                   + (f" Mức {fail['pallet_ca']} pallet/ca không đạt: {fail['ly_do']}." if fail else ' Mức cao nhất đã thử vẫn đạt.'), bold=True)
        s.gap()

    s.section('G. KẾT LUẬN', 8)
    verdict = all(e['ket_qua'] != BAD for e in rows)
    s.text(f"{'ĐẠT' if verdict else 'KHÔNG ĐẠT'}: khu sorting {'xử lý kịp' if verdict else 'không xử lý kịp'} "
           f"{plan['pallet']} pallet lẻ ({plan['thung_tb']:,.0f} thùng) mỗi ca với {tb['cong_nhan']} công nhân.",
           bold=True, color='006100' if verdict else '9C0006')
    s.text(f"Công nhân là nguồn lực chính: làm việc {r['tb_cong_nhan']:.1f}%, rảnh {100 - r['tb_cong_nhan']:.1f}%. "
           f"Băng tải dùng {util:.1%} năng lực; vị trí cấp băng có pallet TB {v['tb']:.2f}/{tb['vi_tri']}.")
    hoan = [f['hoan'] for f in r['theo_tang']]
    if hoan and max(hoan) > 1.3 * max(1, min(hoan)):
        s.text('Lưu ý: thùng gom hoàn không đều giữa các tầng ('
               + ', '.join(f"T{f['tang']} {f['hoan'] / n:,.0f}" for f in r['theo_tang'])
               + ' thùng/ca).', color='9C0006')
    if bt['so_lan_duoi_buoc']:
        s.text(f"Lưu ý: {bt['so_lan_duoi_buoc'] / max(1, bt['so_cap']):.1%} cặp thùng cách nhau < {bt['buoc_m']:g} m tại điểm nhập băng nghiêng; "
               'thực tế công nhân phải chờ khe trống vài phần mười giây, không ảnh hưởng năng lực.', color='9C0006')
    s.text('Kết quả giả định Module 1 giao pallet đều và Module 4 (U1) nhận thùng ngay ở đầu nhánh. Khi ghép module cần dùng số thực tế.')
    ws.freeze_panes = 'A4'


def _days(ws, r):
    floors = [f['tang'] for f in r['theo_tang']]
    s = Sheet(ws, [8, 11, 11, 12, 12, 12] + [10] * len(floors) + [11, 12, 13] + [11] * len(r['cong_nhan']))
    s.title('KẾT QUẢ THEO NGÀY', 'Mỗi dòng là 1 ca, tính trong cửa sổ thời gian của ca.')
    s.header(['Ngày', 'Pallet đến', 'Pallet bốc hết', 'Thùng kế hoạch', 'Thùng lên băng', 'Thùng đến tầng']
             + [f'Tầng {f}' for f in floors] + ['Gom hoàn', 'Pallet tồn cuối ca', 'Bốc 1 pallet TB (phút)']
             + [f"{o['id']} làm việc %" for o in r['cong_nhan']])
    first = s.row
    for d in r['ngay']:
        s.line([d['ngay'], d['pallet_den'], d['pallet_het'], d['thung_ke_hoach'], d['thung_len_bang'], d['thung_den_tang']]
               + [d['theo_tang'][str(f)] if str(f) in d['theo_tang'] else d['theo_tang'].get(f, 0) for f in floors]
               + [d['hoan'], d['pallet_ton_cuoi_ca'], d['chu_ky_pallet_phut']['tb']] + d['op_lam_viec'],
               fmt={9 + len(floors): '0.0', **{k: PCT for k in range(10 + len(floors), 12 + len(floors) + len(r['cong_nhan']))}})
    last = s.row - 1
    ch = BarChart()
    ch.type, ch.grouping, ch.overlap = 'col', 'stacked', 100
    ch.title = 'Thùng đến từng tầng theo ngày'
    ch.y_axis.title = 'thùng'
    for col in range(7, 7 + len(floors)):
        ch.add_data(Reference(ws, min_col=col, min_row=first - 1, max_row=last), titles_from_data=True)
    ch.set_categories(Reference(ws, min_col=1, min_row=first, max_row=last))
    ch.height, ch.width = 8, 18
    ws.add_chart(ch, f'B{s.row + 2}')


def _hours(ws, r):
    floors = [f['tang'] for f in r['theo_tang']]
    n_ops = len(r['cong_nhan'])
    s = Sheet(ws, [8, 8, 10] + [11] * (7 + len(floors) + n_ops))
    shift_h = int(r['thong_so']['cycle_duration_s'] // 3600)
    s.title('KẾT QUẢ THEO GIỜ', 'Phần 1: trung bình theo giờ trong ca (bỏ ngày 1). Phần 2: từng giờ của cả kỳ.')
    steady = {d['ngay'] for d in (r['ngay'][1:] if len(r['ngay']) > 1 else r['ngay'])}

    def vals(h):
        tt = h['theo_tang']
        return ([h['pallet_den'], h['pallet_het'], h['thung_len_bang'], h['thung_den_tang']]
                + [tt[str(f)] if str(f) in tt else tt.get(f, 0) for f in floors]
                + list(h['op_lam_viec']) + [h['vi_tri_ban_tb'], h['pallet_cho_tb'], h['thung_tren_bang_tb']])
    head = (['Pallet đến', 'Pallet bốc hết', 'Thùng lên băng', 'Thùng đến tầng'] + [f'Tầng {f}' for f in floors]
            + [f"{o['id']} làm việc %" for o in r['cong_nhan']] + ['Vị trí có pallet TB', 'Pallet chờ TB', 'Thùng trên băng TB'])
    s.section('1. TRUNG BÌNH THEO GIỜ TRONG CA', len(head) + 1)
    s.header(['Giờ trong ca'] + head)
    first = s.row
    for hh in range(1, shift_h + 1):
        rows = [h for h in r['gio'] if h['gio_trong_ca'] == hh and h['ngay'] in steady]
        nrow = max(1, len(rows))
        sums = [sum(v) / nrow for v in zip(*[vals(h) for h in rows])] if rows else [0.0] * len(head)
        s.line([hh] + sums, fmt={k: '0.0' for k in range(2, len(head) + 2)})
    last = s.row - 1
    ch = LineChart()
    ch.title = 'Thùng lên băng / đến tầng theo giờ trong ca'
    ch.y_axis.title = 'thùng / giờ'
    for col in (4, 5):
        ch.add_data(Reference(ws, min_col=col, min_row=first - 1, max_row=last), titles_from_data=True)
    ch.set_categories(Reference(ws, min_col=1, min_row=first, max_row=last))
    ch.height, ch.width = 8, 16
    ws.add_chart(ch, f'B{s.row + 2}')
    s.gap(18)
    s.section('2. TỪNG GIỜ', len(head) + 3)
    s.header(['Giờ', 'Ngày', 'Giờ trong ca'] + head)
    for h in r['gio']:
        s.line([h['gio'], h['ngay'], h['gio_trong_ca']] + vals(h), fmt={k: '0.0' for k in range(8 + len(floors), 12 + len(floors) + n_ops)})


def _floors(ws, r):
    n = r['so_ngay']
    s = Sheet(ws, [8, 8, 12, 12, 12, 12, 14, 14, 14, 14])
    s.title('THEO TẦNG VÀ NHÁNH SORTING', f'Tổng {n} ca. Đầu nhánh = điểm bàn giao thùng cho công nhân U1 (Module 4).')
    s.section('1. THEO TẦNG', 10)
    s.header(['Tầng', '', 'Thùng đến', 'Thùng/ca', 'Đến U1', 'Gom hoàn', 'Pallet hoàn', 'Vận chuyển TB', 'Vận chuyển max', 'Quãng đường TB (m)'])
    first = s.row
    for f in r['theo_tang']:
        st = f['van_chuyen_s']
        s.line([f['tang'], '', f['thung'], f['thung'] / n, f['den_u1'], f['hoan'], f['pallet_hoan'], hms(st['tb'] / 60), hms(st['max'] / 60),
                f['quang_duong_m']], fmt={4: '#,##0', 10: '0.0'})
    last = s.row - 1
    ch = BarChart()
    ch.type, ch.grouping, ch.overlap = 'col', 'stacked', 100
    ch.title = 'Thùng đến U1 và thùng gom hoàn theo tầng'
    for col in (5, 6):
        ch.add_data(Reference(ws, min_col=col, min_row=first - 1, max_row=last), titles_from_data=True)
    ch.set_categories(Reference(ws, min_col=1, min_row=first, max_row=last))
    ch.height, ch.width = 7, 14
    ws.add_chart(ch, f'L{first - 1}')
    s.gap()
    s.section('2. THEO NHÁNH', 10)
    s.header(['Tầng', 'Nhánh', 'Thùng đến', 'Thùng/ca', 'Đến U1', 'Đến U1/giờ', 'Gom hoàn', 'Vận chuyển TB', 'Vận chuyển max'])
    hours = r['ky_danh_gia_s'] / 3600
    for b in r['theo_nhanh']:
        st = b['van_chuyen_s']
        s.line([b['tang'], b['nhanh'], b['thung'], b['thung'] / n, b['den_u1'], b['den_u1'] / hours, b['hoan'], hms(st['tb'] / 60), hms(st['max'] / 60)],
               fmt={4: '#,##0', 6: '0.0'})


def _workers(ws, r):
    s = Sheet(ws, [14, 12, 14, 14, 14, 16])
    s.title('CÔNG NHÂN BỐC THÙNG LÊN BĂNG', 'Làm việc = đang đi / bốc / đặt thùng. Rảnh = không còn thùng trên vị trí nào.')
    s.header(['Công nhân', 'Thùng', 'Chu kỳ thực (giây)', 'Làm việc %', 'Rảnh %', 'Bốc ở pallet khác'])
    for o in r['cong_nhan']:
        s.line([o['id'], o['thung'], o['chu_ky_s'], o['lam_viec'], o['ranh'], o['ho_tro_cheo']], fmt={2: '#,##0', 3: '0.00', 4: PCT, 5: PCT})
    s.gap()
    s.text('Theo ngày (làm việc %):', bold=True)
    s.header(['Ngày'] + [o['id'] for o in r['cong_nhan']])
    for d in r['ngay']:
        s.line([d['ngay']] + d['op_lam_viec'], fmt={k: PCT for k in range(2, 2 + len(r['cong_nhan']))})


def _pallets(ws, r):
    s = Sheet(ws, [9, 8, 13, 13, 8, 13, 13, 14])
    s.title('CHI TIẾT PALLET LẺ', 'Mốc thời gian tính bằng giờ từ đầu kỳ.')
    s.header(['Pallet', 'Thùng', 'Đến (giờ)', 'Vào vị trí (giờ)', 'Vị trí', 'Bốc hết (giờ)', 'Chờ vị trí (phút)', 'Bốc hết sau (phút)'])
    h = lambda t: t / 3600 if t is not None else None  # noqa: E731
    for x in r['pallet']:
        placed, empty = x.get('placed_s'), x.get('empty_s')
        s.line([x['id'] + 1, x['cartons'], h(x['arrival_s']), h(placed), x.get('spot'), h(empty),
                (placed - x['arrival_s']) / 60 if placed is not None else None,
                (empty - placed) / 60 if empty is not None and placed is not None else None],
               fmt={3: '0.000', 4: '0.000', 6: '0.000', 7: '0.00', 8: '0.00'})
    ws.freeze_panes = 'A5'


def _sweep(ws, r, sweep):
    s = Sheet(ws, [14, 12, 12, 14, 14, 14, 14, 14, 50])
    s.title('NĂNG LỰC TỐI ĐA — QUÉT TẢI',
            f"Mỗi mức tải chạy {sweep['so_ngay']} ca, cùng {r['thiet_bi']['cong_nhan']} công nhân và {r['thiet_bi']['vi_tri']} vị trí. "
            'Đạt = đủ các tiêu chí ĐẠT của sheet Tong_Quan.')
    s.header(['Pallet/ca', 'Hệ số KH', 'Thùng/ca', 'Pallet bốc hết %', 'Công nhân làm việc %', 'Pallet chờ vị trí max',
              'Pallet tồn cuối ca max', 'Đánh giá', 'Lý do'])
    for x in sweep['ket_qua']:
        s.line([x['pallet_ca'], x['he_so'], x['thung_ca'], x['dap_ung_pallet'], x['cong_nhan_pct'], hms(x['cho_vi_tri_max_phut']),
                x['ton_cuoi_ca_max'], OK if x['dat'] else BAD, x['ly_do']],
               fmt={2: '0.0', 3: '#,##0', 4: '0.0%', 5: PCT}, verdict_col=8)


def _assumptions(ws, r):
    s = Sheet(ws, [118])
    s.title('GIẢ ĐỊNH, GIỚI HẠN VÀ CÁCH ĐỌC', 'Quy tắc đầy đủ: modules/sorting/QUY_TAC_SORTING.md')
    for t in [
        'Logic sorting chạy bằng chính code của mô hình toàn nhà máy (controller.py, loose_goods.py): chu kỳ công nhân, hai công nhân dùng '
        'chung pallet, tuyến thùng qua băng tải, băng nghiêng, xoắn ốc và vòng sorting từng tầng, tọa độ theo CAD.',
        'Module chỉ thay hai đầu bàn giao: Module 1 (đặt pallet lẻ < 10 thùng/SKU vào vị trí cấp băng) và Module 4 '
        '(công nhân U1 nhận thùng ở đầu nhánh sorting — trong module này thùng rời hệ thống ngay khi đến đầu nhánh).',
        'Đầu vào đều: pallet đến rải đều trong ca; số thùng mỗi pallet theo kế hoạch xe tải (28–34 thùng).',
        'Chia thùng: thùng thứ k lên tầng (k mod 4)+1; trong mỗi tầng chia vòng tròn 6 nhánh. Gom hoàn kho 30% lượng thùng của mỗi tầng '
        '(đếm riêng từng nhánh: cứ 10 thùng của nhánh có 3 thùng hoàn).',
        'Băng tải không mô phỏng va chạm/xếp hàng giữa các thùng (như mô hình tổng); khoảng cách thùng chỉ được kiểm tra và báo cáo.',
        'Thời gian vận chuyển trên băng lấy theo code mô hình tổng; vận tốc hiệu dụng thấp hơn cấu hình vì code tổng giới hạn theo băng pallet '
        '(conveyor_speed 0,6 m/s, tính trên khoảng cách thẳng giữa 2 đầu tuyến).',
        'Không mô phỏng: nghỉ giữa ca, thùng hỏng/quét lỗi, kẹt băng, thùng quá khổ.',
        '',
        'ĐỀ XUẤT BỔ SUNG CHO BÁO CÁO LÃNH ĐẠO:',
        '1. N-1: chỉ 1 công nhân (--set operator_count=1) — năng lực còn lại có đủ kế hoạch không.',
        '2. Pallet đến dồn theo đợt xe (ghép với kết quả Module 1) thay cho rải đều.',
        '3. Kiểm tra năng lực U1 từng nhánh khi làm Module 4 (thùng đến U1/giờ ở sheet Theo_Tang_Nhanh là đầu vào).',
    ]:
        s.text(t, bold=True) if t.startswith('ĐỀ XUẤT') else s.para(t)
