"""Excel report of Module 4 - Vận chuyển. Same layout as the other module reports:
input -> output -> plan -> fulfilment -> verdict, then the performance of every resource."""
import math
import sys
from datetime import datetime
from pathlib import Path

from openpyxl import Workbook
from openpyxl.chart import BarChart, LineChart, Reference

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from report_common import save_workbook, BAD, INFO, OK, WRAP, Sheet, hms  # noqa: E402

PCT = '0.0'
GROUP_NAME = {'U1': 'Công nhân U1 (bóc thùng sorting)', 'Z05': 'Công nhân Zone 05 (kéo + bóc pallet kho)',
              'U2': 'Công nhân U2 (bóc thùng Zone 05)', 'P1': 'Công nhân P1 (picking + đóng gói)'}


def trend_ok(values):
    """Backlog at shift end must not keep growing: mean of the second half <= mean of the first half + 1."""
    steady = values[1:] if len(values) > 1 else values
    half = max(1, len(steady) // 2)
    first, second = sum(steady[:half]) / half, sum(steady[-half:]) / half
    return second <= first + 1, first, second, max(steady)


def evaluate(r):
    p, plan, tg, n, period = r['thong_so'], r['ke_hoach_ca'], r['tong'], r['so_ngay'], r['ky_danh_gia_s']
    S = p['cycle_duration_s']
    cyc = r['chu_ky_phut']
    rows = []
    kho = r.get('kho_luu_tru') or {}
    target = kho.get('muc_tieu_ra_ngay')
    if target:
        need = target * n
        got = sum(kho['ra']['lo'])
        allow = kho['so_ban_picking'] * kho['lo_moi_rack_ra']
        rows.append({'chi_tieu': 'Đầu ra khu lưu trữ: số LỌ AGV đưa từ Kho 04 ra bàn picking',
                     'cach_tinh': f"{target:,} lọ/ngày × {n} ngày; 1 rack = {kho['lo_moi_rack_ra']} lọ. ĐẠT khi ≥ {need - allow:,} "
                                  f"(trừ 1 rack đang dùng dở mỗi bàn cuối kỳ). Thực tế TB {got / n:,.0f} lọ/ngày",
                     'ke_hoach': need, 'thuc_te': got, 'dap_ung': got / need, 'ket_qua': OK if got >= need - allow else BAD})
    pack = r['thiet_bi'].get('lo_moi_thung_dong_goi')
    if target and p.get('units_per_pack_carton'):
        need = target * n
        got = tg['p1_dong_goi'] * pack
        allow = kho['so_ban_picking'] * pack
        rows.append({'chi_tieu': 'P1: số LỌ lấy từ rack AGV và đóng gói tại trạm picking',
                     'cach_tinh': f"{target:,} lọ/ngày × {n} ngày; {pack} lọ/thùng đóng gói. ĐẠT khi ≥ {need - allow:,} "
                                  f"(trừ 1 thùng đang đóng dở mỗi trạm cuối kỳ). Thực tế TB {got / n:,.0f} lọ/ngày",
                     'ke_hoach': need, 'thuc_te': got, 'dap_ung': got / need, 'ket_qua': OK if got >= need - allow else BAD})
    # U1: cartons to unpack (not set aside for return); allowance from the fastest arrival -> done cycle.
    need = tg['u1_den']
    per_s = need / period if period else 0
    a = int(math.ceil(cyc['u1_den_xong']['min'] * 60 * per_s)) + r['thiet_bi']['nhanh_u1'] * r['thiet_bi']['tang']
    rows.append({'chi_tieu': 'U1: thùng lẻ đã bóc vào tote trên rack',
                 'cach_tinh': f'Thùng đến U1 cần bóc trong {n} ca . ĐẠT khi ≥ {need - a:,} '
                              f'(trừ thùng đến trong chu trình nhanh nhất cuối kỳ + 1 thùng đang bóc mỗi nhánh)',
                 'ke_hoach': need, 'thuc_te': tg['u1_boc'], 'dap_ung': tg['u1_boc'] / need if need else None,
                 'ket_qua': OK if tg['u1_boc'] >= need - a else BAD})
    # Zone 05: warehouse pallets pulled off the floor gates.
    need = plan['lenh_kho'] * n
    a = int(math.ceil((cyc['z05_lenh_len_cong']['min'] + cyc['cong_cho_keo']['min']) * 60 / (S / plan['lenh_kho']))) + 1
    rows.append({'chi_tieu': 'Zone 05: pallet kho đã kéo khỏi cổng xuất tầng',
                 'cach_tinh': f'Lệnh xuất kho (bóc hết + xuất tạm) trong {n} ca. ĐẠT khi ≥ {need - a:,} (trừ {a} lệnh đặt sát cuối kỳ)',
                 'ke_hoach': need, 'thuc_te': tg['z05_keo'], 'dap_ung': tg['z05_keo'] / need, 'ket_qua': OK if tg['z05_keo'] >= need - a else BAD})
    # U2: cartons of the warehouse pallets put into totes. The supply side (pallets pulled in time) is the Zone 05 criterion;
    # here U2 must keep up with what Zone 05 brings: only the cartons standing in the U2 staging places may be left.
    per_full, take = int(p['z05_cartons_per_pallet']), int(p['z05_partial_unpack_cartons'])
    need = (plan['xuat_het'] * per_full + (plan['lenh_kho'] - plan['xuat_het']) * take) * n
    staging = int(r['thiet_bi'].get('cho_u2', 3)) * r['thiet_bi']['tram_u2'] * r['thiet_bi']['tang']
    floor_u2 = tg['z05_thung_giao_u2'] - staging
    rows.append({'chi_tieu': 'U2: thùng của pallet kho đã bóc vào tote trên rack',
                 'cach_tinh': f'Kế hoạch = {plan["xuat_het"]} × {per_full} + {plan["lenh_kho"] - plan["xuat_het"]} × {take} thùng mỗi ca. '
                              f'ĐẠT khi U2 theo kịp Zone 05: ≥ {floor_u2:,} (thùng đã giao tới trạm U2 {tg["z05_thung_giao_u2"]:,} '
                              f'trừ {staging} chỗ chờ trước trạm)',
                 'ke_hoach': need, 'thuc_te': tg['u2_boc'], 'dap_ung': tg['u2_boc'] / need, 'ket_qua': OK if tg['u2_boc'] >= floor_u2 else BAD})
    # Returns (partial + odd) handed to the warehouse at the gate.
    p95 = cyc['hoan_vi_tri_den_giao']['p95'] * 60
    started = tg['hoan_tam_bat_dau']
    got = tg['hoan_tam_giao']
    a = sum(1 for x in r['hoan'] if x.get('start_s') is not None and period - p95 <= x['start_s'] < period)
    rows.append({'chi_tieu': 'Pallet hoàn (xuất tạm) đã đẩy vào cổng cho kho',
                 'cach_tinh': f'So với pallet hoàn đã bắt đầu trong kỳ ({started}). ĐẠT khi ≥ {max(0, started - a):,} '
                              f'(trừ {a} pallet bắt đầu trong {p95 / 60:.1f} phút cuối kỳ = chu trình hoàn P95)',
                 'ke_hoach': started, 'thuc_te': got, 'dap_ung': got / started if started else None,
                 'ket_qua': OK if got >= started - a else BAD})
    for key, name, how in [('u1_ton_cuoi_ca', 'Thùng chờ U1 cuối ca không tăng dần', 'Thùng đến đầu nhánh nhưng chưa bóc xong lúc hết ca'),
                           ('z05_ton_cuoi_ca', 'Pallet kho chờ Zone 05 cuối ca không tăng dần', 'Lệnh đã đặt nhưng pallet chưa được kéo khỏi cổng lúc hết ca')]:
        ok, first, second, mx = trend_ok([d[key] for d in r['ngay']])
        rows.append({'chi_tieu': name, 'cach_tinh': f'{how}. So TB nửa sau với nửa đầu các ngày ổn định',
                     'ke_hoach': f'≤ {first + 1:.1f}', 'thuc_te': f'nửa sau {second:.1f} (max {mx})', 'dap_ung': None, 'ket_qua': OK if ok else BAD})
    g = cyc['cong_cho_keo']
    rows.append({'chi_tieu': 'Cổng xuất tầng bận chờ Zone 05 kéo pallet',
                 'cach_tinh': 'Pallet lên cổng → được kéo khỏi cổng. Module 2 đang giả định 40 giây',
                 'ke_hoach': '—', 'thuc_te': f"TB {hms(g['tb'])}, P95 {hms(g['p95'])}, max {hms(g['max'])}", 'dap_ung': None, 'ket_qua': INFO})
    w = cyc['z05_lenh_len_cong']
    rows.append({'chi_tieu': 'Kho phải giữ pallet vì Zone 05 hết vị trí',
                 'cach_tinh': 'Lệnh đặt → pallet được lên cổng (chờ vị trí bóc trống hoặc cổng trống)',
                 'ke_hoach': '—', 'thuc_te': f"TB {hms(w['tb'])}, P95 {hms(w['p95'])}, max {hms(w['max'])}", 'dap_ung': None, 'ket_qua': INFO})
    p1 = p.get('p1_cartons_per_station_per_shift')
    if p1 and all(d.get('p1_ton_cuoi_ca') is not None for d in r['ngay']):
        need = int(p1) * r['thiet_bi']['tram_p1'] * r['thiet_bi']['tang'] * n
        ok, first, second, mx = trend_ok([d['p1_ton_cuoi_ca'] for d in r['ngay']])
        rows.append({'chi_tieu': 'P1: đóng gói theo nhu cầu, đơn tồn cuối ca không tăng dần',
                     'cach_tinh': f'{p1} thùng/trạm/ca. Đơn tồn = nhu cầu đã phát − đã đóng gói lúc hết ca (ca 1 có thời gian khởi động). '
                                  f'So TB nửa sau ({second:,.0f}) với nửa đầu ({first:,.0f}) các ngày ổn định',
                     'ke_hoach': need, 'thuc_te': tg['p1_dong_goi'], 'dap_ung': tg['p1_dong_goi'] / need,
                     'ket_qua': OK if ok else BAD})
    else:
        rows.append({'chi_tieu': 'P1: năng lực đóng gói (chạy liên tục)', 'cach_tinh': 'Chưa có nhu cầu đơn hàng: P1 làm liên tục như mô hình tổng',
                     'ke_hoach': '—', 'thuc_te': f"{tg['p1_dong_goi'] / n:,.0f} thùng/ca", 'dap_ung': None, 'ket_qua': INFO})
    return rows


def export(r, out_dir):
    out_dir = Path(out_dir)
    wb = Workbook()
    _overview(wb.active, r)
    _days(wb.create_sheet('Theo_Ngay'), r)
    _hours(wb.create_sheet('Theo_Gio'), r)
    _floors(wb.create_sheet('Theo_Tang'), r)
    _routes(wb.create_sheet('Lo_Tuyen_AGV'), r)
    _workers(wb.create_sheet('Cong_Nhan'), r)
    _orders(wb.create_sheet('Pallet_Zone05'), r)
    _assumptions(wb.create_sheet('Gia_Dinh_Gioi_Han'), r)
    path = out_dir / f"Bao_Cao_Van_Chuyen_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
    save_workbook(wb, path)
    try:
        save_workbook(wb, out_dir / 'Bao_Cao_Van_Chuyen_Moi_Nhat.xlsx')
    except PermissionError:
        print('Cảnh báo: Bao_Cao_Van_Chuyen_Moi_Nhat.xlsx đang mở trong Excel nên chưa cập nhật; xem file có dấu thời gian.', flush=True)
    return path


def _resources(r):
    """(name, three-state, count) for every resource group, busiest first."""
    tb = r['thiet_bi']
    res = [(GROUP_NAME[g], r['tb_cong_nhan'][g], len(r['cong_nhan'][g])) for g in ('U1', 'Z05', 'U2', 'P1')]
    res += [(f'AGV {g}', r['tb_agv'][g], tb[f'agv_{g.lower()}'] * tb['tang']) for g in ('U1', 'U2', 'P1')]
    return sorted(res, key=lambda x: -x[1]['lam_viec'])


def _overview(ws, r):
    ws.title = 'Tong_Quan'
    p, plan, tb, n, tg = r['thong_so'], r['ke_hoach_ca'], r['thiet_bi'], r['so_ngay'], r['tong']
    shift_h = p['cycle_duration_s'] / 3600
    period_h = r['ky_danh_gia_s'] / 3600
    s = Sheet(ws, [36, 50, 16, 16, 14, 13, 14, 60])
    s.title('BÁO CÁO MODULE 4 — VẬN CHUYỂN KHU 4 TẦNG',
            f'AGV lộ tuyến a–f, Zone 05 bóc pallet kho, trạm unpack U1/U2, picking & đóng gói P1. Kỳ đánh giá: {n} ca × {shift_h:g} giờ. '
            f'Xuất lúc {r["thoi_diem_xuat"]}. Thời gian máy chạy: {r["wall_s"] / 60:.0f} phút.')

    s.section('A. THÔNG SỐ ĐẦU VÀO', 8)
    s.header(['Nhóm', 'Thông số', 'Giá trị', 'Đơn vị', 'Ghi chú'])
    for row in [
        ('Thời gian', 'Số ca mô phỏng', n, 'ca', '1 ca/ngày, các ca chạy nối tiếp; mỗi đầu ca AGV đã sạc đầy'),
        ('Đầu vào', 'Thùng lẻ đến đầu nhánh sorting / ca', plan['thung_le'], 'thùng',
         f"Đầu ra Module 3. Đến đều, dừng {float(p.get('last_order_before_end_s') or 0) / 60:.0f} phút trước khi hết ca"),
        ('Đầu vào', 'Pallet kho đến cổng xuất tầng / ca', plan['lenh_kho'], 'pallet',
         f"Đầu ra Module 2: {plan['xuat_het']} bóc hết + {plan['lenh_kho'] - plan['xuat_het']} xuất tạm (lấy {p['z05_partial_unpack_cartons']}/{p['z05_cartons_per_pallet']} thùng)"),
        ('Đầu vào', 'Số hộp/lọ trong 1 thùng', tb.get('lo_moi_thung', 1), 'lọ', 'Dùng chung cho tote vào và ra khu lưu trữ; U1/U2 lấy từng lọ'),
        ('Đầu ra yêu cầu', 'Đầu ra khu lưu trữ ra bàn picking mỗi ngày', p.get('storage_out_units_per_day') or 'Không đặt', 'lọ', '1 ngày = 1 ca. Không liên kết với lượng vào kho'),
        ('Đầu vào', 'Nhu cầu P1', p.get('p1_cartons_per_station_per_shift') or 'Liên tục', 'thùng/trạm/ca',
         ('Tính từ yêu cầu: lọ/ngày ÷ lọ/thùng đóng gói ÷ số trạm, làm tròn lên' if p.get('storage_out_units_per_day') else
          'GIẢ ĐỊNH cân bằng vật tư: hộp U1 + U2 đưa vào Kho 04 mỗi ca ÷ số trạm. Liên tục = làm hết năng lực như mô hình tổng')
         if p.get('p1_cartons_per_station_per_shift') else 'Liên tục = làm hết năng lực như mô hình tổng'),
        ('Đối tượng', 'Công nhân U1 / Zone 05 / U2 / P1 mỗi tầng', f"{tb['nhanh_u1']} / {tb['cn_z05']} / {tb['tram_u2']} / {tb['tram_p1']}", 'người',
         f"× {tb['tang']} tầng = {tb['tang'] * (tb['nhanh_u1'] + tb['cn_z05'] + tb['tram_u2'] + tb['tram_p1'])} người. Vị trí theo CAD"),
        ('Thiết bị', 'AGV U1 / U2 / P1 mỗi tầng', f"{tb['agv_u1']} / {tb['agv_u2']} / {tb['agv_p1']}", 'xe',
         f"× {tb['tang']} tầng = {tb['tang'] * (tb['agv_u1'] + tb['agv_u2'] + tb['agv_p1'])} xe. Chung 1 mạng đường + điều phối thời gian theo tầng"),
        ('Thiết bị', 'Vị trí bóc pallet Zone 05 / ô Khu 06 mỗi tầng', f"{tb['vi_tri_z05']} / {tb['o_k06']}", 'vị trí', ''),
        ('Thiết bị', 'Thùng / rack (U1, U2, P1); sức chứa trolley', f"{tb['thung_moi_rack_u1']}, {tb['thung_moi_rack_u2']}, {tb['thung_moi_rack_p1']}; {tb['suc_chua_trolley']}",
         'thùng', f"{tb.get('lo_moi_thung', 1)} lọ/thùng. Kịch bản: u1_cartons_per_rack / u2_cartons_per_rack (chỉ chạy nhanh)"),
        ('Thông số', 'U1: mở thùng / lấy hộp', f"{p['u1_open_carton_s']:g} / {p['u1_pick_box_s']:g}", 'giây', ''),
        ('Thông số', 'U2: mở thùng / lấy hộp', f"{p['u2_open_carton_s']:g} / {p['u2_pick_box_s']:g}", 'giây', ''),
        *([('Đầu vào', 'Số lọ đóng vào 1 thùng tại trạm picking', p['units_per_pack_carton'], 'lọ', 'Lấy từ rack AGV; thùng có thể lấy tiếp từ rack kế tiếp'),
           ('Thông số', 'P1: đóng gói 1 lọ', p['p1_pack_unit_s'], 'giây', ''),
           ('Thông số', 'P1: lấy thùng rỗng + đặt thùng xong sang bên', p['p1_carton_handle_s'], 'giây',
            f"1 thùng = {p['units_per_pack_carton'] * p['p1_pack_unit_s'] + p['p1_carton_handle_s']:.1f} giây")]
          if p.get('units_per_pack_carton') else
          [('Thông số', 'P1: thao tác cơ sở', p['p1_pick_box_s'], 'giây', f"1 thùng ≈ {(tb.get('lo_moi_thung', 1) + 2) * .72 * p['p1_pick_box_s']:.0f} giây")]),
        ('Thông số', 'Vận tốc AGV U1 / U2 / P1', f"{p['u1_agv_speed']:g} / {p['u2_agv_speed']:g} / {p['p1_agv_speed']:g}", 'm/s', 'S-curve, quay tại chỗ'),
        ('Thông số', 'Zone 05: đi bộ / kéo pallet tay', f"{p['z05_walk_speed']:g} / {p['dock_pallet_speed']:g}", 'm/s', ''),
        ('Khâu sau', 'Thang xuất lấy pallet hoàn khỏi cổng', p['return_gate_takeaway_s'], 'giây', 'Module 2'),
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

    kho = r.get('kho_luu_tru')
    if kho:
        s.section('B2. KHU LƯU TRỮ (KHO 04) — VÀO VÀ RA TÍNH RIÊNG, CHƯA LIÊN KẾT', 8)
        s.header(['Chiều', 'Cách tính', 'Rack / ngày', 'Lọ / ngày', 'Yêu cầu', '', '', 'Ghi chú'])
        for name, how, side, target in [
                ('Đầu vào khu lưu trữ', 'Rack tote đầy từ U1 + U2 về Kho 04 (lộ tuyến d)', kho['vao'], None),
                ('Đầu ra khu lưu trữ', 'Rack có hàng từ Kho 04 ra bàn picking (lộ tuyến e)', kho['ra'], kho['muc_tieu_ra_ngay'])]:
            s.line([name, how, sum(side['rack']) / n, sum(side['lo']) / n, target or '—', '', '', f"{kho['lo_moi_thung']} lọ/tote"],
                   fmt={3: '#,##0', 4: '#,##0', 5: '#,##0'})
        s.gap()

    s.section('C. TẦN SUẤT ĐẦU VÀO / ĐẦU RA CỦA CÔNG ĐOẠN', 8)
    s.header(['Dòng hàng', 'Đầu vào / ca', 'Tần suất vào / giờ', 'Tần suất ra / giờ', 'Nhịp ra TB (giây)', 'Ra / vào', '', 'Ghi chú'])
    per_full, take = int(p['z05_cartons_per_pallet']), int(p['z05_partial_unpack_cartons'])
    u2_in = plan['xuat_het'] * per_full + (plan['lenh_kho'] - plan['xuat_het']) * take
    for name, unit, rin, got, note in [
            ('U1: thùng lẻ → tote', f"{plan['thung_le']:,} thùng", plan['thung_le'] / shift_h, tg['u1_boc'], '24 trạm U1'),
            ('Zone 05: pallet kho kéo khỏi cổng', f"{plan['lenh_kho']} pallet", plan['lenh_kho'] / shift_h, tg['z05_keo'], '2 thang xuất × 4 tầng'),
            ('U2: thùng pallet kho → tote', f"{u2_in:,} thùng", u2_in / shift_h, tg['u2_boc'], ''),
            ('Hoàn kho xuất tạm (bàn giao Module 2)', f"{plan['lenh_kho'] - plan['xuat_het']} pallet", (plan['lenh_kho'] - plan['xuat_het']) / shift_h,
             tg['hoan_tam_giao'], ''),
            ('P1: thùng đã đóng gói', p.get('p1_cartons_per_station_per_shift') and f"{p['p1_cartons_per_station_per_shift'] * tb['tram_p1'] * tb['tang']:,} thùng" or 'liên tục',
             (p['p1_cartons_per_station_per_shift'] * tb['tram_p1'] * tb['tang'] / shift_h) if p.get('p1_cartons_per_station_per_shift') else None,
             tg['p1_dong_goi'], f"{tb['tram_p1'] * tb['tang']} trạm"),
            ('AGV: chuyến hoàn thành (a–f)', '', None, tg['agv_chuyen'], 'Chi tiết theo lộ tuyến: mục D')]:
        rout = got / period_h
        s.line([name, unit, rin, rout, 3600 / rout if rout else None, rout / rin if rin else None, '', note],
               fmt={3: '0.0', 4: '0.0', 5: '0.0', 6: '0.0%'})
    s.gap()

    s.section('D. HIỆU SUẤT ĐỐI TƯỢNG', 8)
    s.header(['Đối tượng', 'Cách đọc', 'Số lượng', 'Làm việc', 'Chờ', 'Rảnh', '', 'Ghi chú'])
    for name, st, qty in _resources(r):
        how = ('Chờ = có việc nhưng đợi AGV đổi rack/trolley, đợi trạm U2 trống' if not name.startswith('AGV')
               else 'Làm việc = đang chạy / nâng hạ; chờ = đợi đường (điều phối giao thông)')
        s.line([name, how, qty, st['lam_viec'] / 100, st['cho'] / 100, st['ranh'] / 100, '', ''], fmt={4: '0.0%', 5: '0.0%', 6: '0.0%'})
    s.header(['Lộ tuyến AGV', 'Mã nhiệm vụ', 'Chuyến/ca', 'Chu kỳ TB', 'P95', '', '', 'Mô tả'])
    for x in r['lo_tuyen']:
        st = x['chu_ky_s']
        s.line([f"{x['lo_tuyen']} — {x['khu']}", x['ma'], x['chuyen'] / n, hms(st['tb'] / 60), hms(st['p95'] / 60), '', '', x['mo_ta']],
               fmt={3: '#,##0'})
    gt = r['giao_thong_agv']
    s.line(['Giao thông AGV', 'Thời gian chờ đường mỗi lượt chạy', gt['trips'], None, None, None, '',
            f"TB {gt['wait_s'] / max(1, gt['trips']):.1f} giây/lượt, lớn nhất {gt['max_wait_s']:.0f} giây"])
    s.gap()

    s.section('E. THỜI GIAN CHU TRÌNH', 8)
    s.header(['Chỉ tiêu', 'Cách tính', 'Trung bình', 'P95', 'Lớn nhất', 'Nhỏ nhất', '', 'Ghi chú'])
    cyc = r['chu_ky_phut']
    for key, name, how in [('u1_cho_mo', 'Thùng chờ ở đầu nhánh U1', 'Đến đầu nhánh → công nhân U1 mở thùng'),
                           ('u1_den_xong', 'Chu trình U1', 'Đến đầu nhánh → hộp đã vào tote'),
                           ('z05_lenh_len_cong', 'Pallet kho chờ lên cổng', 'Lệnh xuất → pallet lên cổng (chờ vị trí bóc / cổng trống)'),
                           ('cong_cho_keo', 'Cổng chờ Zone 05 kéo', 'Pallet lên cổng → được kéo khỏi cổng'),
                           ('z05_boc_pallet', 'Bóc 1 pallet Zone 05', 'Bắt đầu bóc → thùng cuối rời pallet'),
                           ('z05_cong_den_u2_xong', 'Chu trình pallet bóc hết', 'Lên cổng → thùng cuối đã vào tote U2'),
                           ('hoan_vi_tri_den_giao', 'Chu trình pallet hoàn', 'Bắt đầu đưa về → đẩy vào cổng xong'),
                           ('hoan_cho_cong', 'Pallet hoàn chờ cổng trống', 'Đến chỗ chờ cạnh cổng → cổng trống')]:
        st = cyc[key]
        s.line([name, how, hms(st['tb']), hms(st['p95']), hms(st['max']), hms(st['min']), '', f"{st['n']:,} lượt"])
    s.gap()

    s.section('F. SỐ LIỆU BÀN GIAO CHO CÁC MODULE KHÁC', 8)
    s.header(['Bàn giao', 'Giá trị Module 4', '', '', '', '', '', 'Dùng cho'])
    s.line(['Cổng xuất tầng bận chờ Zone 05 kéo (TB / P95)', f"{cyc['cong_cho_keo']['tb'] * 60:.0f} / {cyc['cong_cho_keo']['p95'] * 60:.0f} giây",
            '', '', '', '', '', 'Module 2: gate_clear_s (đang giả định 40 giây)'])
    s.line(['Pallet xuất tạm: bóc → bắt đầu hoàn (TB)', hms(cyc['z05_boc_pallet']['tb']), '', '', '', '', '',
            'Module 2: partial_return_after_s (đang giả định 10 phút)'])
    s.line(['Thùng chờ ở đầu nhánh U1 (max)', f"{r['max']['u1_cho']} thùng (cả 24 nhánh)", '', '', '', '', '', 'Module 3: nhánh sorting phải chứa được'])
    s.gap()

    s.section('G. KẾT LUẬN', 8)
    verdict = all(e['ket_qua'] != BAD for e in rows)
    s.text(f"{'ĐẠT' if verdict else 'KHÔNG ĐẠT'}: khu 4 tầng {'xử lý kịp' if verdict else 'không xử lý kịp'} {plan['thung_le']:,} thùng lẻ và "
           f"{plan['lenh_kho']} pallet kho mỗi ca với {tb['tang'] * (tb['agv_u1'] + tb['agv_u2'] + tb['agv_p1'])} AGV.",
           bold=True, color='006100' if verdict else '9C0006')
    if kho:
        s.text(f"Khu lưu trữ mỗi ngày: vào {sum(kho['vao']['lo']) / n:,.0f} lọ, ra bàn picking {sum(kho['ra']['lo']) / n:,.0f} lọ"
               + (f" (yêu cầu {kho['muc_tieu_ra_ngay']:,})." if kho['muc_tieu_ra_ngay'] else '.'))
    for e in rows:
        if e['ket_qua'] == BAD:
            s.text(f"Không đạt: {e['chi_tieu']} ({e['thuc_te']:,} / {e['ke_hoach']:,})." if isinstance(e['thuc_te'], int) and isinstance(e['ke_hoach'], int)
                   else f"Không đạt: {e['chi_tieu']} ({e['thuc_te']}).", color='9C0006')
    res = _resources(r)
    s.text('Nguồn lực bận nhất: ' + '; '.join(f"{nm} làm việc {st['lam_viec']:.0f}%" for nm, st, _ in res[:3]) + '.')
    u2 = r['tb_cong_nhan']['U2']
    if u2['cho'] > 3 * max(1.0, u2['lam_viec']):
        s.text(f"Công nhân U2 chỉ làm việc {u2['lam_viec']:.0f}% và chờ {u2['cho']:.0f}%: mỗi rack U2 chứa {tb['thung_moi_rack_u2']} thùng "
               f"({tb['hop_moi_thung']} hộp/thùng) nên AGV U2 phải đổi rack rất thường xuyên — nhánh U2 phụ thuộc AGV U2.")
    p1w = r['tb_cong_nhan']['P1']
    if p1w['cho'] > p1w['lam_viec']:
        s.text(f"P1 chờ AGV {p1w['cho']:.0f}% thời gian: năng lực P1 bị giới hạn bởi AGV P1 (rack hàng / trolley thùng rỗng), không phải công nhân.")
    s.text('Kết quả giả định Module 2 và Module 3 giao hàng đều; khi ghép module cần dùng số thực tế (mục F).')
    ws.freeze_panes = 'A4'


def _days(ws, r):
    s = Sheet(ws, [8] + [12] * 15)
    s.title('KẾT QUẢ THEO NGÀY', 'Mỗi dòng là 1 ca, tính trong cửa sổ thời gian của ca.')
    s.header(['Ngày', 'Thùng đến U1', 'U1 bóc xong', 'Thùng chờ U1 cuối ca', 'Lệnh kho', 'Zone 05 kéo', 'Pallet chờ cuối ca',
              'U2 bóc xong', 'Hoàn xuất tạm', 'P1 đóng gói', 'AGV chuyến', 'Cổng chờ kéo TB (phút)', 'P1 đơn tồn cuối ca', 'Kho 04 vào (lọ)', 'Kho 04 ra (lọ)', 'P1 đóng gói (lọ)'])
    first = s.row
    for d in r['ngay']:
        s.line([d['ngay'], d['u1_den'], d['u1_boc'], d['u1_ton_cuoi_ca'], d['z05_lenh'], d['z05_keo'], d['z05_ton_cuoi_ca'],
                d['u2_boc'], d['hoan_tam'], d['p1_dong_goi'], d['agv_chuyen'], d['cong_cho_keo_phut']['tb'], d.get('p1_ton_cuoi_ca'), d.get('kho_vao_lo'), d.get('kho_ra_lo'), d.get('p1_lo')],
               fmt={12: '0.00', 14: '#,##0', 15: '#,##0', 16: '#,##0'})
    last = s.row - 1
    ch = BarChart()
    ch.title = 'Thùng bóc U1 / U2 và đóng gói P1 theo ngày'
    for col in (3, 8, 10):
        ch.add_data(Reference(ws, min_col=col, min_row=first - 1, max_row=last), titles_from_data=True)
    ch.set_categories(Reference(ws, min_col=1, min_row=first, max_row=last))
    ch.height, ch.width = 8, 18
    ws.add_chart(ch, f'B{s.row + 2}')


def _hours(ws, r):
    cols = ['u1_den', 'u1_boc', 'z05_keo', 'u2_boc', 'p1_dong_goi', 'agv_chuyen', 'u1_cho_tb', 'z05_cho_tb', 'vi_tri_z05_tb', 'u2_hang_cho_tb']
    head = ['Thùng đến U1', 'U1 bóc', 'Zone 05 kéo', 'U2 bóc', 'P1 đóng gói', 'AGV chuyến', 'Thùng chờ U1 TB', 'Pallet chờ Zone 05 TB',
            'Vị trí Zone 05 bận TB', 'Thùng chờ U2 TB']
    s = Sheet(ws, [8, 8, 10] + [12] * len(cols))
    shift_h = int(r['thong_so']['cycle_duration_s'] // 3600)
    s.title('KẾT QUẢ THEO GIỜ', 'Phần 1: trung bình theo giờ trong ca (bỏ ngày 1). Phần 2: từng giờ của cả kỳ.')
    steady = {d['ngay'] for d in (r['ngay'][1:] if len(r['ngay']) > 1 else r['ngay'])}
    s.section('1. TRUNG BÌNH THEO GIỜ TRONG CA', len(cols) + 1)
    s.header(['Giờ trong ca'] + head)
    first = s.row
    for hh in range(1, shift_h + 1):
        rows = [h for h in r['gio'] if h['gio_trong_ca'] == hh and h['ngay'] in steady]
        nrow = max(1, len(rows))
        s.line([hh] + [sum(x[c] for x in rows) / nrow for c in cols], fmt={k: '0.0' for k in range(2, len(cols) + 2)})
    last = s.row - 1
    ch = LineChart()
    ch.title = 'Bóc U1 / U2 và đóng gói P1 theo giờ trong ca'
    ch.y_axis.title = 'thùng / giờ'
    for col in (3, 5, 6):
        ch.add_data(Reference(ws, min_col=col, min_row=first - 1, max_row=last), titles_from_data=True)
    ch.set_categories(Reference(ws, min_col=1, min_row=first, max_row=last))
    ch.height, ch.width = 8, 16
    ws.add_chart(ch, f'B{s.row + 2}')
    s.gap(18)
    s.section('2. TỪNG GIỜ', len(cols) + 3)
    s.header(['Giờ', 'Ngày', 'Giờ trong ca'] + head)
    for h in r['gio']:
        s.line([h['gio'], h['ngay'], h['gio_trong_ca']] + [h[c] for c in cols], fmt={k: '0.0' for k in range(10, 14)})


def _floors(ws, r):
    n = r['so_ngay']
    s = Sheet(ws, [8, 12, 12, 12, 12, 12, 12, 12])
    s.title('THEO TẦNG', f'Tổng {n} ca.')
    s.header(['Tầng', 'Thùng đến U1', 'U1 bóc', 'Zone 05 kéo', 'U2 bóc', 'Hoàn xuất tạm', 'P1 đóng gói', 'AGV chuyến'])
    first = s.row
    for f in r['theo_tang']:
        s.line([f['tang'], f['u1_den'], f['u1_boc'], f['z05_keo'], f['u2_boc'], f['hoan_tam'], f['p1_dong_goi'], f['agv_chuyen']])
    last = s.row - 1
    ch = BarChart()
    ch.title = 'Thùng bóc / đóng gói theo tầng'
    for col in (3, 5, 7):
        ch.add_data(Reference(ws, min_col=col, min_row=first - 1, max_row=last), titles_from_data=True)
    ch.set_categories(Reference(ws, min_col=1, min_row=first, max_row=last))
    ch.height, ch.width = 7, 14
    ws.add_chart(ch, f'J{first - 1}')
    s.gap()
    s.section('P1 THEO TRẠM (thùng đóng gói cả kỳ)', 10)
    s.header(['Tầng'] + [f'Trạm {k}' for k in range(1, 1 + r['thiet_bi']['tram_p1'])])
    for f in r['theo_tang']:
        s.line([f['tang']] + [x['thung'] for x in r['p1_theo_tram'] if x['tang'] == f['tang']])


def _routes(ws, r):
    n = r['so_ngay']
    s = Sheet(ws, [16, 10, 10, 12, 12, 12, 12, 12, 12, 12, 60])
    s.title('LỘ TUYẾN VÀ XE AGV', 'Một nhiệm vụ đổi gồm 2 chiều: mang đồ đầy đi + mang đồ trống về (ví dụ b + a).')
    s.section('1. THEO LỘ TUYẾN', 11)
    s.header(['Mã nhiệm vụ', 'Lộ tuyến', 'Khu', 'Chuyến', 'Chuyến/ca', 'Chu kỳ TB', 'P95', 'Lớn nhất', 'T1 / T2 / T3 / T4', '', 'Mô tả'])
    for x in r['lo_tuyen']:
        st = x['chu_ky_s']
        s.line([x['ma'], x['lo_tuyen'], x['khu'], x['chuyen'], x['chuyen'] / n, hms(st['tb'] / 60), hms(st['p95'] / 60), hms(st['max'] / 60),
                ' / '.join(str(v) for v in x['theo_tang'].values()), '', x['mo_ta']], fmt={5: '#,##0'})
    s.gap()
    s.section('2. THEO XE', 11)
    s.header(['Xe', 'Nhóm', 'Tầng', 'Chuyến', 'Quãng đường (m)', 'Làm việc %', 'Chờ đường %', 'Rảnh %', 'Sạc (giờ)', 'Pin cuối kỳ %'])
    for a in r['agv']:
        s.line([a['id'], a['nhom'], a['tang'], a['chuyen'], a['quang_duong_m'], a['lam_viec'], a['cho'], a['ranh'], a['sac_gio'], a['pin_cuoi']],
               fmt={5: '#,##0', 6: PCT, 7: PCT, 8: PCT, 9: '0.0', 10: '0'})


def _workers(ws, r):
    s = Sheet(ws, [16, 8, 12, 12, 12, 12, 12])
    s.title('CÔNG NHÂN', 'Làm việc + Chờ + Rảnh = 100%. Chờ = có việc nhưng đợi AGV / trạm sau.')
    s.header(['Công nhân', 'Tầng', 'Thùng', 'Hộp', 'Làm việc %', 'Chờ %', 'Rảnh %'])
    for g in ('U1', 'Z05', 'U2', 'P1'):
        for w in r['cong_nhan'][g]:
            s.line([w['id'], w['tang'], w['thung'], w['hop'], w['lam_viec'], w['cho'], w['ranh']], fmt={3: '#,##0', 4: '#,##0', 5: PCT, 6: PCT, 7: PCT})
    ws.freeze_panes = 'A5'


def _orders(ws, r):
    s = Sheet(ws, [9, 11, 8, 8, 13, 13, 13, 13, 13, 13])
    s.title('CHI TIẾT PALLET KHO TẠI ZONE 05', 'Mốc thời gian tính bằng giờ từ đầu kỳ.')
    s.header(['Lệnh', 'Loại', 'Thang', 'Tầng', 'Đặt lệnh', 'Lên cổng', 'Rời cổng', 'Bắt đầu bóc', 'Bóc xong', 'U2 xong'])
    h = lambda t: t / 3600 if t is not None else None  # noqa: E731
    for x in r['lenh']:
        s.line([x['id'] + 1, 'Xuất tạm' if x['partial'] else 'Bóc hết', x['port'], x.get('floor'), h(x['t']), h(x.get('gate_s')), h(x.get('cleared_s')),
                h(x.get('unpack_s')), h(x.get('picked_s')), h(x.get('u2_done_s'))], fmt={k: '0.000' for k in range(5, 11)})
    ws.freeze_panes = 'A5'


def _assumptions(ws, r):
    s = Sheet(ws, [118])
    s.title('GIẢ ĐỊNH, GIỚI HẠN VÀ CÁCH ĐỌC', 'Quy tắc đầy đủ: modules/van_chuyen/QUY_TAC_VAN_CHUYEN.md')
    for t in [
        'Logic khu 4 tầng chạy bằng chính code của mô hình toàn nhà máy (controller.py): chu kỳ công nhân U1/Zone 05/U2/P1, AGV đi theo mạng '
        'đường CAD với điều phối khung thời gian, sạc pin, Kho 04, Khu 06, tọa độ theo CAD.',
        'Module chỉ thay hai đầu bàn giao: Module 3 (thùng xuất hiện ở đầu nhánh sorting, không chạy băng) và Module 2 (pallet được đặt lên cổng '
        'xuất tầng; pallet hoàn đẩy vào cổng được thang xuất lấy sau thời gian cố định).',
        'Pallet kho: tầng nhận do quy tắc của mô hình tổng (_claim_z05_spot: ưu tiên tầng có vị trí bóc và cổng trống). Lệnh xuất luân phiên 2 thang.',
        'Thùng lẻ: chia vòng 4 tầng, trong tầng chia vòng 6 nhánh.',
        'P1: mô hình tổng làm liên tục (rack hàng lấy từ Kho 04 không giới hạn). Module mặc định đặt nhu cầu = cân bằng vật tư '
        '(hộp U1 + U2 đưa vào Kho 04 mỗi ca ÷ số trạm) — GIẢ ĐỊNH chờ nhu cầu đơn hàng thực tế. Đặt null để đo năng lực tối đa.',
        'Sức chứa trolley, số hộp/thùng lấy theo config.json (gắn với số model 3D). Số thùng/rack U1/U2 đổi được khi chạy nhanh (kịch bản).',
        'Không mô phỏng: sự cố AGV, nghỉ giữa ca, đơn hàng thực tế của P1.',
        '',
        'ĐỀ XUẤT BỔ SUNG CHO BÁO CÁO LÃNH ĐẠO:',
        '1. Tăng sức chứa rack U2 (số thùng/rack) hoặc thêm AGV U2 — giảm thời gian công nhân U2 chờ AGV. '
        'Chạy thử: --set u2_cartons_per_rack=16 (kết quả mẫu trong reports/van_chuyen/kich-ban-rack-U2-16).',
        '2. Nhu cầu đơn hàng P1 thực tế (thùng/ca) để chấm đạt thay cho chạy liên tục.',
        '3. N-1: 1 AGV mỗi nhóm nghỉ — còn đạt không.',
    ]:
        s.text(t, bold=True) if t.startswith('ĐỀ XUẤT') else s.para(t)
