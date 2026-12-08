"""Tạo Excel liệt kê toàn bộ process của khu: reports/tong_hop/Process_Toan_Khu.xlsx"""
import os, sys
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter

OUT = sys.argv[1] if len(sys.argv) > 1 else 'reports/tong_hop/Process_Toan_Khu.xlsx'

# (mã, khu vực, tên process, đầu vào, đầu ra, công suất/ca, [(thao tác, thiết bị/người, thời gian/thông số, điều kiện chờ/ưu tiên)])
P = []
def proc(ma, khu, ten, vao, ra, cs, steps): P.append((ma, khu, ten, vao, ra, cs, steps))

proc('IN-01', 'I. Inbound (Docking)', 'Dỡ xe tải & xếp pallet đi kho (pallet chẵn + lẻ >10 thùng/SKU)',
     'Xe tải 200 thùng rời (60 xe/ca, cách 480 s)', 'Pallet đã quấn màng tại buffer nhập kho (8 ô)', '280 pallet/ca (150 chẵn + 130 lẻ >10)',
 [('Xe vào hàng chờ chung, vào cửa dock rảnh trước', 'Xe tải / 11 cửa dock', '—', 'Mỗi cửa 1 xe; xe chờ trước được phục vụ trước'),
  ('Nhận công nhân chính (người thứ 2 hỗ trợ nếu rảnh)', 'Công nhân dock (nhóm chung 7 người)', '—', 'Cần ≥1 người chính mới dỡ; có xe khác chờ người thì người hỗ trợ rời đi'),
  ('Đặt pallet trống từ chồng pallet vào vị trí xếp', 'Công nhân + xe nâng tay', '20 s', '—'),
  ('Scan mã pallet', 'Công nhân dock', '10 s', '—'),
  ('Dỡ từng thùng khỏi xe, xếp lên pallet', 'Công nhân dock', '5–10 s/thùng (tổng 3–5 phút/pallet)', 'Người hỗ trợ đặt pallet trống mới trong lúc người chính kéo pallet đi (gối đầu)'),
  ('Chờ ô trống buffer nhập kho', 'Công nhân + pallet đã xếp', 'Theo thực tế', 'Chỉ vào ô đúng đích; chọn ô trống số nhỏ nhất 1→8; hết ô thì chờ tại cửa'),
  ('Scan SKU, nhập số lượng', 'Công nhân dock', '20 s', '—'),
  ('Quấn màng', 'Công nhân dock', '30 s', '—'),
  ('Chờ qua lối đi chung', 'Công nhân dock', 'Theo thực tế', 'Tối đa 8 người kéo cùng lúc, đoạn lối đi (±1,5 m quanh cửa) không chồng nhau'),
  ('Kéo pallet bằng xe nâng tay tới ô buffer, hạ xuống, rút xe', 'Công nhân + xe nâng tay', 'Kéo 1,0 m/s, lối y≈−5,35 m', '—'),
  ('Quay về cửa bằng xe nâng tay rỗng', 'Công nhân dock', 'Đi 0,6–0,8 m/s, lối y≈−4,15 m', 'Xe được giải phóng ngay khi thùng cuối rời xe')])
proc('IN-02', 'I. Inbound (Docking)', 'Dỡ xe tải & xếp pallet đi sorting (pallet lẻ <10 thùng/SKU)',
     'Xe tải 200 thùng rời', 'Pallet tại 8 vị trí cấp băng tải sorting', '120 pallet/ca',
 [('Xe vào cửa dock, nhận công nhân chính', 'Xe tải / công nhân dock', '—', 'Như IN-01'),
  ('Đặt pallet trống vào vị trí xếp', 'Công nhân + xe nâng tay', '20 s', '—'),
  ('Dỡ từng thùng, xếp lên pallet (không scan SKU, không quấn màng)', 'Công nhân dock', '5–10 s/thùng', '—'),
  ('Chờ vị trí cấp băng trống', 'Công nhân + pallet', 'Theo thực tế', 'Ưu tiên vị trí cạnh băng tải cấp thùng, sau đó vị trí gần x=−7,75 m nhất'),
  ('Kéo pallet tới vị trí cấp băng, hạ xuống, rút xe', 'Công nhân + xe nâng tay', 'Kéo 1,0 m/s', 'Chờ qua lối đi chung như IN-01'),
  ('Quay về cửa', 'Công nhân dock', '0,6–0,8 m/s', '—')])

proc('SO-01', 'II. Sorting', 'Bốc thùng lẻ lên băng tải & chuyển lên 4 tầng',
     'Pallet lẻ <10 thùng/SKU tại 8 vị trí cấp băng', 'Thùng tới đầu nhánh sorting của tầng đích (24 nhánh)', '120 pallet ≈ 3.560 thùng/ca',
 [('Pallet vào vị trí cấp băng trống đầu tiên theo thứ tự ưu tiên', 'Docking / vị trí cấp băng', 'Pallet đến cách ~240 s', 'Hết vị trí thì pallet chờ ở Docking'),
  ('Công nhân đi sang pallet, cúi, bốc 1 thùng trên cùng', 'Công nhân bốc thùng (2 người, vị trí theo CAD)', '3–5 s/thùng; đi 0,6–0,8 m/s', 'Ưu tiên pallet ở vị trí của mình, rồi sang giúp pallet khác'),
  ('Đặt thùng lên băng tải thùng', 'Công nhân bốc thùng', '—', 'Vị trí chỉ giải phóng khi thùng cuối pallet đã lên băng'),
  ('Chọn tầng đích và nhánh', 'Hệ thống', '—', 'Thùng thứ k lên tầng (k mod 4)+1; nhánh = k div 4, chia vòng 6 nhánh'),
  ('Băng tải → băng nghiêng → xoắn ốc → vòng sorting → nhánh', 'Băng tải thùng', '1,0 m/s (khoảng 0,5–1 m/s)', 'Không mô phỏng xếp hàng/va chạm thùng; khoảng cách tối thiểu 0,6 m dùng để kiểm tra')])

proc('ST-01', 'III. Lưu trữ (kho tự động)', 'Nhập kho',
     'Pallet tại buffer nhập kho (8 ô)', 'Pallet nằm trong ô kệ', '280 pallet/ca (cách ~103 s)',
 [('Xe nâng nhận pallet theo thứ tự vào ô (hàng đợi chung)', 'Xe nâng (2 xe)', '1,8 m/s', 'Xin lối đi khu dock; mỗi lúc chỉ 1 xe ra/vào khu ô buffer'),
  ('Nâng pallet, lùi, quay ra lối chở hàng, chạy về cổng nhập', 'Xe nâng', '—', 'Ô buffer được trả ngay khi xe ra khỏi khu ô'),
  ('Chọn cổng nhập', 'Hệ thống', '—', 'Ưu tiên cổng rảnh và không có xe chờ; xen kẽ theo số pallet'),
  ('Đặt pallet lên băng xích (khoá cổng nhập)', 'Xe nâng + thang nhập', 'Thang hạ & ổn định 2 s', 'Về bãi đỗ; nếu có pallet chờ và pin ổn thì đi lấy tiếp, không vào bãi đỗ'),
  ('Bàn xoay đầu băng xích xoay pallet 90°', 'Bàn xoay', '4 s (giả định)', '—'),
  ('Thang nâng pallet tới tầng kệ, chuyển sang bàn đệm tầng', 'Thang nhập (2 thang)', '0,6 m/s, ổn định 2 s', 'Tầng kệ luân phiên 1→9; thang chờ khi bàn đệm đã đủ 1 pallet'),
  ('Gọi shuttle của tầng (ưu tiên cao ngay khi xe nâng tới cổng)', 'Shuttle (10 xe: 9 chính + 1 dự phòng)', '—', 'Chạy sẵn về gần thang'),
  ('Shuttle nâng mâm lấy pallet, chở tới ô, hạ mâm, ra lối đi gần nhất', 'Shuttle', '1,0 m/s; định vị 5 s, đổi hướng 5 s, nâng mâm 2,5 s', 'Ô kệ xoay vòng theo danh sách ô cất của layout')])
proc('ST-02', 'III. Lưu trữ (kho tự động)', 'Xuất kho',
     'Lệnh xuất (300 bóc hết + 75 xuất tạm)', 'Pallet ra cổng xuất tầng 1–4', '375 lệnh/ca (cách ~77 s)',
 [('Bộ điều phối xuất lấy lệnh từ hàng đợi chung', 'Điều phối xuất (2 bộ, mỗi bộ ≤8 lệnh cùng lúc)', '—', 'Lệnh thứ 3, 8, 13… là xuất tạm'),
  ('Chọn tầng xuất', 'Hệ thống', '—', 'Xoay vòng tầng 1→4, ưu tiên tầng có cổng rảnh; lấy pallet cũ nhất (FIFO)'),
  ('Xin khoá bàn đệm xuất rồi xin shuttle; shuttle chở pallet tới bàn đệm', 'Shuttle', '1,0 m/s', '—'),
  ('Thang xuất lên tầng kệ, nhận pallet, xuống tầng xuất', 'Thang xuất (2 thang, mỗi thang 4 tầng)', 'Ổn định 2 s mỗi điểm dừng', 'Nhận pallet thì trả bàn đệm'),
  ('Đưa pallet ra góc rồi ra cổng', 'Thang xuất', '—', 'Xin khoá góc chuyển, khoá cổng'),
  ('Pallet nằm ở cổng tới khi khu bóc thùng sau xuất kho kéo đi', 'Cổng xuất tầng', '≈40 s', 'Cổng bận trong thời gian này')])
proc('ST-03', 'III. Lưu trữ (kho tự động)', 'Hoàn kho (pallet xuất tạm còn 10 thùng)',
     'Pallet dư đưa về cổng tầng', 'Pallet nằm lại đúng ô cũ', '≈75 pallet/ca',
 [('Giai đoạn 1: kéo pallet ra chỗ chờ cạnh cổng', 'Công nhân khu bóc thùng sau xuất kho', '30 s', 'Không giữ khoá nào của kho'),
  ('Chờ nếu thang xuất đang có lệnh xuất bóc hết', 'Pallet hoàn', 'Tối đa 120 s', 'Hàng xuất được ưu tiên hơn hàng hoàn'),
  ('Giai đoạn 2: đẩy pallet vào cổng', 'Công nhân khu bóc thùng sau xuất kho', '30 s', 'Xin khoá theo thứ tự cố định: bàn đệm → thang xuất → góc → cổng'),
  ('Thang xuất nhận pallet, nâng lên tầng kệ, chuyển sang bàn đệm', 'Thang xuất', 'Ổn định 2 s', '—'),
  ('Shuttle cất pallet vào ô cũ', 'Shuttle', '1,0 m/s', 'Pallet hoàn trở thành tồn kho, có thể xuất lại')])
proc('ST-04', 'III. Lưu trữ (kho tự động)', 'Sạc pin thiết bị',
     'Thiết bị chạy đủ giờ hoặc pin thấp', 'Thiết bị đầy pin', 'Mỗi đầu ca đầy pin',
 [('Shuttle chạy liên tục 7 giờ (hoặc pin ≤20%) thì đi sạc', 'Shuttle', 'Sạc 2 giờ', 'Shuttle dự phòng được thang chuyển shuttle đưa tới tầng thay thế'),
  ('Xe nâng người lái chạy 6–8 giờ thì sạc', 'Xe nâng', 'Sạc 2–3 giờ', 'Sạc đêm đầu ca: tất cả đầy pin')])

proc('UN-01', 'IV. Bóc thùng sau xuất kho', 'Kéo pallet khỏi cổng & hạ thùng',
     'Pallet nằm ở cổng xuất tầng', 'Thùng tại trạm lấy lọ; pallet dư đẩy lại vào cổng', '375 pallet/ca (300 bóc hết + 75 xuất tạm)',
 [('Chọn tầng cho pallet: tầng có vị trí bóc trống và cổng trống trước', 'Hệ thống', '6 vị trí bóc/tầng', 'Hết vị trí hoặc cổng bận thì pallet chờ'),
  ('Kéo pallet khỏi cổng bằng xe nâng tay theo hành lang x=−2,95 m', 'Công nhân kéo pallet + xe nâng tay (16 người, 4/tầng)', '—', 'Cổng được giải phóng khi pallet rời'),
  ('Hạ từng thùng khỏi pallet', 'Công nhân kéo pallet + hạ thùng', '—', 'Bóc hết 30 thùng; xuất tạm hạ 20 thùng, còn 10'),
  ('Mang thùng tới trạm lấy lọ còn chỗ', 'Công nhân', '—', 'Mỗi trạm chờ tối đa 3 thùng'),
  ('Pallet xuất tạm: sau khi hạ 20 thùng, kéo/đẩy pallet 10 thùng về cổng', 'Công nhân + xe nâng tay', 'Chờ ≈600 s sau xuất', 'Chuyển sang ST-03'),
  ('AGV forklift chuyển pallet trong khu (1 xe/tầng)', 'AGV forklift', '0,8 m/s', 'Mỗi xe có 1 trạm sạc riêng tại bãi đỗ; chạy 8 giờ → sạc 3 giờ')])
proc('UN-02', 'IV. Bóc thùng sau xuất kho', 'Lấy hộp vào tote trên rack',
     'Thùng tại trạm lấy lọ', 'Rack tote đầy (8 tote) đưa về Kho 04; thùng rỗng vào trolley', '≈10.400 hộp-thùng/ca (6 trạm/tầng, 2 người/trạm)',
 [('Mở thùng', 'Công nhân lấy lọ (2 người/trạm, 48 người)', '1,2 s', '—'),
  ('Lấy hộp/lọ đặt vào tote trên rack', 'Công nhân lấy lọ', '1,5 s/lọ (chia theo số người/trạm)', '2 người làm 1 thùng mất 1/2 thời gian'),
  ('Bỏ thùng rỗng vào trolley', 'Công nhân lấy lọ', '—', 'Trolley đủ 20 thùng thì gọi AGV đổi trolley'),
  ('Rack đủ 8 thùng thì gọi AGV đổi rack', 'Công nhân + AGV', 'Thời gian AGV đổi không đổi', 'Công nhân chờ AGV nếu AGV chưa tới'),
  ('AGV mang rack đầy về Kho 04 và rack trống ra trạm; mang trolley đầy về Khu 06 và trolley trống ra', 'AGV (2 xe/tầng)', 'Xem AG-01, AG-02', '—')])
proc('UN-03', 'IV. Bóc thùng sau sorting', 'Bóc thùng sau sorting vào tote',
     'Thùng tới đầu 24 nhánh sorting', 'Rack tote đầy đưa về Kho 04; thùng rỗng vào trolley', '≈3.560 thùng/ca (6 trạm/tầng, 1 người/trạm)',
 [('Thùng tới đầu nhánh sorting, chờ công nhân', 'Nhánh sorting', '—', 'Thùng chờ ở đầu nhánh'),
  ('Mở thùng', 'Công nhân bóc thùng sau sorting (24 người)', '1,2 s', '—'),
  ('Lấy hộp đặt vào tote trên rack', 'Công nhân', '1,5 s/lọ', '—'),
  ('Bỏ thùng rỗng vào trolley', 'Công nhân', '—', 'Trolley đủ 20 thùng → AGV đổi trolley'),
  ('Rack đủ 8 thùng → AGV đổi rack', 'Công nhân + AGV (2 xe/tầng)', '—', 'Công nhân chờ AGV nếu chưa tới')])

proc('AG-01', 'V. Vận chuyển AGV', 'Đổi rack tote: khu bóc thùng ↔ Kho 04',
     'Rack tote đầy tại trạm bóc thùng', 'Rack trống tại trạm', 'Theo số rack đầy',
 [('Nhận lệnh đổi rack từ trạm', 'AGV khu bóc thùng (2 xe/tầng/khu)', '—', 'Giữ chỗ khung thời gian từng nút, không va chạm'),
  ('Chở rack tote đầy về Kho 04 (lưu trữ)', 'AGV', 'Vận tốc theo config', '—'),
  ('Lấy rack tote trống, chở ra trạm', 'AGV', '—', 'Về vị trí chờ, kết thúc 1 chuyến (gồm cả 2 chiều)')])
proc('AG-02', 'V. Vận chuyển AGV', 'Đổi trolley thùng rỗng: khu bóc thùng ↔ Khu 06',
     'Trolley thùng rỗng đầy tại trạm', 'Trolley trống tại trạm', 'Theo số trolley đầy',
 [('Nhận lệnh đổi trolley khi đủ 20 thùng', 'AGV khu bóc thùng', '—', '—'),
  ('Chở trolley đầy về Khu 06 tập kết', 'AGV', '—', '—'),
  ('Mang trolley trống ra trạm', 'AGV', '—', 'Kết thúc chuyến')])
proc('AG-03', 'V. Vận chuyển AGV', 'Sạc pin AGV',
     'AGV cần sạc', 'AGV đầy pin', 'Sạc đêm mỗi ca',
 [('Kiểm tra pin sau mỗi nhiệm vụ', 'AGV', '—', 'Kiểm tra bởi bộ điều phối AGV'),
  ('Về trạm sạc, sạc', 'AGV', 'Theo config', 'Sau lượt sạc đầu ca, đánh thức nhóm AGV để trạm đang chờ AGV tiếp tục')])

proc('PK-01', 'VI. Picking + đóng gói', 'Cấp rack tote từ Kho 04 và rack trống về',
     'Rack hàng tại Kho 04', 'Rack hàng tại bàn picking', '800.000 lọ/ngày (yêu cầu)',
 [('Gọi trước 3 rack cho mỗi trạm', 'Hệ thống', '3 rack gọi trước', 'Rack hết giữa chừng thì đổi rack rồi lấy tiếp'),
  ('AGV cất rack trống vào Kho 04', 'AGV picking (55 xe, ~5 xe/trạm)', '—', '—'),
  ('AGV mang rack tote có hàng ra bàn picking', 'AGV', 'Đổi rack 10 s', 'Rack = 8 tote × 80 lọ')])
proc('PK-02', 'VI. Picking + đóng gói', 'Cấp trolley thùng rỗng và đưa trolley trống về Khu 06',
     'Trolley thùng rỗng tại Khu 06', 'Trolley thùng rỗng tại bàn picking', 'Theo số thùng đóng',
 [('Đưa trolley trống về Khu 06', 'AGV', '—', 'Trolley không chặn trạm (kịch bản 55 AGV)'),
  ('Mang trolley chứa thùng rỗng ra bàn picking', 'AGV', 'Sức chứa 20 thùng', '—')])
proc('PK-03', 'VI. Picking + đóng gói', 'Picking lọ vào thùng thành phẩm',
     'Rack tote + thùng rỗng', 'Thùng thành phẩm đã đóng', '400 thùng/trạm/ca, 10 trạm/tầng',
 [('Lấy thùng rỗng từ trolley, đặt vào vị trí đóng', 'Công nhân picking + đóng gói (5 tay/trạm)', '17,3 s/thùng (lấy thùng + đặt sang bên)', 'Trolley hết → gọi AGV đổi trolley'),
  ('Lấy lọ từ rack tote vào thùng', 'Công nhân picking', '0,5 s/lọ (≈0,85 s/hộp)', '50 lọ/thùng thành phẩm'),
  ('Rack hết → gọi AGV đổi rack', 'Công nhân + AGV', '—', 'Có rack gọi trước nên thường không phải chờ'),
  ('Đóng thùng, đặt sang bên', 'Công nhân picking', '—', 'Bàn giao cho khâu xuất hàng (ngoài phạm vi)')])

HEAD = 'Mã process,Khu vực,Process,Bước,Thao tác,Thiết bị / người thực hiện,Thời gian / thông số,Điều kiện chờ / ưu tiên,Đầu vào,Đầu ra,Công suất / ca'.split(',')

GREEN = PatternFill('solid', fgColor='92D050'); LIGHT = PatternFill('solid', fgColor='E2EFDA')
thin = Side(style='thin', color='999999'); BORD = Border(left=thin, right=thin, top=thin, bottom=thin)
WRAP = Alignment(wrap_text=True, vertical='top')

def sheet_table(ws, head, rows, widths, row0=1):
    for j, h in enumerate(head, 1):
        c = ws.cell(row0, j, h); c.font = Font(bold=True); c.fill = GREEN; c.border = BORD
        c.alignment = Alignment(wrap_text=True, vertical='center', horizontal='center')
    for i, r in enumerate(rows, row0 + 1):
        for j, v in enumerate(r, 1):
            c = ws.cell(i, j, v); c.border = BORD; c.alignment = WRAP
    for j, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(j)].width = w
    ws.freeze_panes = ws.cell(row0 + 1, 1)

wb = Workbook()
ws = wb.active; ws.title = 'Tổng quan process'
ov = [[ma, khu, ten, vao, ra, cs, len(st)] for ma, khu, ten, vao, ra, cs, st in P]
sheet_table(ws, ['Mã process', 'Khu vực', 'Process', 'Đầu vào', 'Đầu ra', 'Công suất / ca', 'Số bước'], ov, [10, 28, 52, 38, 40, 34, 9])
ws.auto_filter.ref = f'A1:G{len(ov)+1}'

ws2 = wb.create_sheet('Chi tiết từng bước')
rows = []
for ma, khu, ten, vao, ra, cs, st in P:
    for n, (tt, tb, tg, dk) in enumerate(st, 1):
        rows.append([ma, khu, ten, n, tt, tb, tg, dk, vao if n == 1 else '', ra if n == len(st) else '', cs if n == 1 else ''])
sheet_table(ws2, HEAD, rows, [10, 26, 40, 6, 48, 34, 30, 48, 30, 30, 26])
ws2.auto_filter.ref = f'A1:K{len(rows)+1}'
for r in range(2, len(rows) + 2):
    if rows[r - 2][3] == 1:
        for c in range(1, 12): ws2.cell(r, c).fill = LIGHT

ws3 = wb.create_sheet('Điểm bàn giao')
ho = [
 ['Inbound', 'Lưu trữ', 'Pallet chẵn + lẻ >10 thùng/SKU tại buffer nhập kho (8 ô)', '280 pallet/ca', 'Hết ô thì Inbound chờ tại cửa với pallet đã xếp'],
 ['Inbound', 'Sorting', 'Pallet lẻ <10 thùng/SKU tại 8 vị trí cấp băng', '120 pallet/ca', 'Hết vị trí thì pallet chờ ở Inbound'],
 ['Sorting', 'Bóc thùng sau sorting', 'Thùng tới đầu 24 nhánh sorting (6 nhánh × 4 tầng)', '≈3.560 thùng/ca', 'Thùng chờ ở đầu nhánh'],
 ['Lưu trữ', 'Bóc thùng sau xuất kho', 'Pallet trên cổng xuất tầng 1–4', '375 pallet/ca', 'Chỉ đưa ra cổng khi tầng đó có vị trí bóc trống và cổng trống'],
 ['Bóc thùng sau xuất kho', 'Lưu trữ', 'Pallet xuất tạm (10 thùng) đẩy vào cổng để hoàn kho', '≈75 pallet/ca', 'Hàng xuất được ưu tiên hơn hàng hoàn, chờ tối đa 120 s'],
 ['Bóc thùng (2 khu)', 'Kho 04 (qua AGV)', 'Rack tote đầy', 'Theo số rack', 'AGV đổi rack'],
 ['Kho 04', 'Picking + đóng gói (qua AGV)', 'Rack tote có hàng tại bàn picking', '800.000 lọ/ngày', 'Gọi trước 3 rack'],
 ['Picking + đóng gói', 'Xuất hàng (ngoài phạm vi)', 'Thùng thành phẩm', '400 thùng/trạm/ca', '—']]
sheet_table(ws3, ['Từ', 'Đến', 'Đối tượng bàn giao', 'Số lượng', 'Điều kiện chặn'], ho, [26, 30, 52, 20, 52])

ws4 = wb.create_sheet('Ghi chú')
notes = [
 ['Nguồn', 'Quy tắc mô phỏng của từng khu và config hiện hành.'],
 ['Picking', 'Mô tả theo kịch bản 55 AGV, 10 trạm/tầng, 5 tay/trạm, 1 ngày.'],
 ['Cần xác nhận', 'Công nhân bóc thùng sau sorting đặt ở khu IV; công nhân dock thuộc Inbound. Trong báo cáo OP, nhóm này đang tính vào khu Sorting & Picking.'],
 ['Chênh lệch tài liệu', 'Quy tắc cũ ghi 56 trạm picking; kịch bản hiện hành dùng 10 trạm/tầng. Thông số thời gian lấy theo config hiện hành.'],
 ['Chỉnh sửa', 'Mỗi dòng 1 bước; lọc theo Mã process hoặc Khu vực ở bộ lọc cột.']]
sheet_table(ws4, ['Mục', 'Nội dung'], notes, [24, 110])

os.makedirs(os.path.dirname(OUT), exist_ok=True)
wb.save(OUT)
print(OUT, len(P), 'process', len(rows), 'bước')
