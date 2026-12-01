# Module 4 — Vận chuyển khu 4 tầng: quy định và quy tắc mô phỏng

Module này gồm AGV chạy các lộ tuyến a–f trong khu 4 tầng và ba khu làm hàng: khu bóc thùng sau sorting, khu bóc thùng sau xuất kho tự động, khu picking + đóng gói thành phẩm. Theo quyết định ngày 2026-11-28, công nhân bóc thùng và đóng gói được gộp vào module này.

## 0. Tên khu

Báo cáo Excel, config và tài liệu dùng tên khu dưới đây. Mã cũ chỉ còn trong code, tên khoá config (`u1_`, `z05_`, `u2_`, `p1_`) và file kết quả JSON. Bảng tên nằm ở `modules/ten_khu.py`.

| Tên khu | Mã trong code | Ghi chú |
|---|---|---|
| Khu bóc thùng sau sorting | U1 | Công nhân ở đầu 24 nhánh sorting, bóc thùng lẻ vào tote trên rack |
| Khu bóc thùng sau xuất kho tự động | Zone 05 + U2 | Gộp 1 khu, công nhân gộp chung. Gồm 2 việc: **kéo pallet + hạ thùng** (mã Zone 05 / Z05) và **lấy lọ vào tote** (mã U2) |
| Khu picking + đóng gói thành phẩm | P1 | 56 trạm picking, lấy lọ từ rack AGV và đóng thùng thành phẩm |

Mã công nhân trong sheet Cong_Nhan: BSS = bóc thùng sau sorting, BXK-KEO / BXK-LO = bóc thùng sau xuất kho (kéo pallet + hạ thùng / lấy lọ vào tote), PDG = picking + đóng gói; T = tầng, N = nhánh, S = trạm, CN = công nhân.

## 1. Phạm vi và điểm bàn giao

| Điểm | Phía trước | Phía sau |
|---|---|---|
| Thùng lẻ đến đầu nhánh sorting (`*U632`) của tầng | Module 3 | Module 4 (công nhân khu bóc thùng sau sorting) |
| Pallet kho nằm trên cổng xuất tầng (cổng của thang xuất 1 hoặc 2) | Module 2 | Module 4 (khu bóc thùng sau xuất kho kéo bằng xe nâng tay) |
| Pallet hoàn (xuất tạm) được đẩy vào cổng xuất tầng | Module 4 | Module 2 (thang xuất đưa về kệ) |
| Thùng thành phẩm đã đóng tại khu picking + đóng gói | Module 4 | Ngoài phạm vi (xuất hàng) |

## 2. Dùng lại code mô hình tổng

Module nạp `controller.py` như thư viện và chạy nguyên các phần sau:

| Phần | Code gốc |
|---|---|
| Bóc thùng sau sorting: mở thùng, lấy hộp đặt vào tote trên rack, bỏ thùng rỗng vào trolley | `carton_trip` (phần sau băng), `u1_operator_cycle` |
| Bóc thùng sau sorting: rack đủ `u1_cartons_per_rack` thùng → AGV đổi rack; trolley đủ `trolley_capacity` thùng → AGV đổi trolley | `u1_agv_swap_cycle`, `u1_trolley_swap_cycle`, `rack_swap`, `trolley_exchange` |
| Bóc thùng sau xuất kho, việc kéo pallet: kéo pallet khỏi cổng bằng xe nâng tay theo hành lang x = −2,95 | `_z05_pull_from_gate`, `_z05_jack_transfer` |
| Bóc thùng sau xuất kho, việc hạ thùng: hạ từng thùng khỏi pallet, mang tới trạm lấy lọ còn chỗ (tối đa `u2_staging_capacity` thùng chờ / trạm) | `z05_unpack_pallet`, `z05_worker_loop` |
| Bóc thùng sau xuất kho, việc lấy lọ: lấy lọ vào tote trên rack, AGV đổi rack/trolley | `u2_carton_trip`, `u2_agv_swap_cycle`, `u2_trolley_swap_cycle` |
| Picking + đóng gói: lấy thùng rỗng từ trolley, lấy lọ từ rack, đóng gói; AGV mang rack hàng (Kho 04) và trolley thùng rỗng (Khu 06) | `p1_station_loop`, `p1_agv_rack_swap_cycle`, `p1_agv_trolley_swap_cycle` |
| AGV: mạng đường CAD, giữ chỗ khung thời gian từng nút (không va chạm), pin và sạc | `agv_trip`, `AN.Traffic`, `AgvZonePool`, `_check_agv_needs_charge` |
| Chọn tầng cho pallet kho: tầng có vị trí bóc trống và cổng trống trước | `_claim_z05_spot` |
| Tọa độ, model 3D | `four_floor_layout.json`, `loose_goods.py`, `four_floor_scene.py`; cảnh 3D lấy nguyên từ `warehouse.sdf` |

Module chỉ thay 3 chỗ:

1. **`follow_path`:** thùng của Module 3 xuất hiện ngay ở đầu nhánh, không chạy băng.
2. **Nguồn pallet kho** (`TransportModule.deliver_pallet`): lệnh đều trong ca, luân phiên 2 thang xuất. Pallet được đặt lên cổng khi đã có vị trí bóc và cổng trống. Đây đúng là thứ tự mà kho tổng thực hiện trong `outbound_worker`.
3. **`_z05_return_partial_pallet`:** giữ nguyên pha 1 (vị trí bóc → chỗ chờ cạnh cổng) và phần đẩy vào cổng. Phần thang xuất và shuttle (Module 2) được thay bằng thời gian lấy đi cố định `return_gate_takeaway_s`; cổng bận trong thời gian này.

## 3. Lộ tuyến AGV a–f

| Lộ tuyến | Mã nhiệm vụ | Nội dung |
|---|---|---|
| a + b | `UNP-U1T`, `UNP-U2T` | Mang trolley chứa thùng rỗng đã đầy từ trạm của hai khu bóc thùng về Khu 06 tập kết (b), rồi mang trolley trống ra trạm (a) |
| c + d | `UNP-U1R`, `UNP-U2R` | Mang rack tote đầy từ trạm của hai khu bóc thùng về Kho 04 lưu trữ (d), rồi mang rack tote trống ra trạm (c) |
| e | `PK-P1R` | Cất rack trống của khu picking + đóng gói vào Kho 04 và mang rack tote có hàng từ Kho 04 ra bàn picking |
| f | `PK-P1T` | Đưa trolley trống của khu picking + đóng gói về Khu 06 và mang trolley chứa thùng rỗng ra bàn picking |

Trong mã nhiệm vụ, U1 = khu bóc thùng sau sorting, U2 = khu bóc thùng sau xuất kho, P1 = khu picking + đóng gói. Mỗi nhiệm vụ đổi gồm cả 2 chiều nên được đếm là 1 chuyến. Thời gian chu trình tính từ lúc AGV nhận lệnh đến khi về vị trí chờ.

## 4. Đầu vào (`van_chuyen_config.json`)

| Khoá | Mặc định | Nguồn |
|---|---|---|
| `units_per_carton` | 80 | Số hộp/lọ trong 1 thùng, 1 rack = 8 tote. Hai khu bóc thùng cộng thời gian lấy cho mỗi lọ; khi `units_per_pack_carton` = null, khu picking + đóng gói = (số lọ + 2) × 0,72 × `p1_pick_box_s`. Cảnh 3D vẫn vẽ 1 hộp, công nhân đứng tại bàn trong thời gian của các lọ còn lại |
| `storage_out_units_per_day` | 800.000 | Lọ/ngày đưa từ Kho 04 ra bàn picking (lộ tuyến e) và đóng gói. Nhu cầu khu picking + đóng gói = làm tròn lên (yêu cầu ÷ lọ/thùng đóng gói ÷ 56 trạm). Đầu vào khu lưu trữ (lộ tuyến d) được đếm riêng, chưa liên kết |
| `units_per_pack_carton` | 50 | Số lọ đóng vào 1 thùng tại trạm picking. Rack trên bàn = 8 tote × `units_per_carton` lọ; hết giữa chừng thì đổi rack rồi lấy tiếp |
| `p1_pack_unit_s` | 0,5 s | Lấy và đóng 1 lọ |
| `p1_carton_handle_s` | 17,3 s | Mỗi thùng: lấy thùng rỗng + đặt thùng xong sang bên (giữ giá trị mô hình cũ) |
| `loose_cartons_per_shift` | 3.560 | Đầu ra Module 3: 120 pallet × 28–34 thùng |
| `outbound_full_per_shift` / `partial_every` | 300 / 5 | 375 lệnh/ca, giống Module 2 |
| `z05_cartons_per_pallet` / `z05_partial_unpack_cartons` | 30 / 20 | config.json |
| `return_gate_takeaway_s` | 30 s | Giả định: thang xuất lấy pallet hoàn khỏi cổng |
| `p1_cartons_per_station_per_shift` | 230 | **Giả định cân bằng vật tư**: số hộp hai khu bóc thùng đưa vào Kho 04 mỗi ca (khoảng 2.500 + 10.400 = 12.900) ÷ 56 trạm. null = làm liên tục như mô hình tổng (đo năng lực tối đa). Bị thay khi có `storage_out_units_per_day` |
| `u1_cartons_per_rack`, `u2_cartons_per_rack` | null (= 8) | Kịch bản sức chứa rack của hai khu bóc thùng. Chỉ dùng khi chạy nhanh, vì cảnh 3D chỉ có model hộp thuốc cho 8 thùng/rack |
| Thời gian thao tác, vận tốc AGV, đi bộ | config.json | |
| `u2_open_carton_s`, `u2_pick_box_s` | 1,2 s / 1,5 s | Khu bóc thùng sau xuất kho, việc lấy lọ: giống khu bóc thùng sau sorting (module này khác config.json: 0,6 s / 0,7 s) |
| `u2_workers_per_station` | 2 | Khu bóc thùng sau xuất kho: số công nhân lấy lọ ở mỗi trạm (6 trạm/tầng). N người cùng làm ở 1 trạm (chung rack, xe đẩy) nên 1 thùng mất 1/N thời gian; thời gian AGV đổi rack không đổi. 2 = 48 người lấy lọ + 16 người kéo pallet + hạ thùng = 64 người cả khu. Xem 3D vẫn vẽ 1 người / trạm |
| `u1_workers_per_station` | 1 | Khu bóc thùng sau sorting: số công nhân / trạm cuối nhánh (6 trạm/tầng), cách tính như trên |
| `p1_workers_per_station` | 1 | Khu picking + đóng gói: số công nhân / bàn picking (14 bàn/tầng), cách tính như trên |

**Số người / thiết bị theo bản vẽ** (`modules/bo_tri.py`). Các danh sách này được dựng lúc nạp `controller.py`, nên file chạy truyền giá trị vào trước khi nạp (biến môi trường `MO_PHONG_BO_TRI`). Chỉ đặt được trong giới hạn của bản vẽ:

| Khoá | Mặc định (bản vẽ) | Giới hạn | Ghi chú |
|---|---|---|---|
| `u1_agvs_per_floor` | 2 | 1..6 | AGV thêm vào đỗ ở trạm chia đều (1 AGV / trạm) |
| `u2_agvs_per_floor` | 2 | 1..6 | |
| `p1_agvs_per_floor` | 6 | 1..14 | |
| `z05_workers_per_floor` | 4 | 2..8, số chẵn | Chia đều 2 khu bóc. Người thứ 3, 4 của khu đứng ở ±1,9 m quanh tâm khu, mỗi người 1 xe nâng tay |
| `z05_spots_per_floor` | 6 | 2..6 | Chỉ giảm được. Muốn nhiều hơn 6 cần bản vẽ mới |

Cảnh 3D tổng (file 31) tự thêm / bớt model AGV, công nhân kéo pallet và xe nâng tay theo các khoá này. Cảnh 3D riêng của Module 4 (file 26) vẫn theo bản vẽ.

Các thông số **cố định theo cảnh 3D**, chỉ đổi được trong `config.json` vì gắn với số model:

| Thông số | Giá trị |
|---|---|
| Thùng / rack khu picking + đóng gói | 8 |
| Sức chứa trolley | 20 |
| Model hộp / thùng (cảnh 3D; thời gian tính theo `units_per_carton`) | 1 |
| Số trạm, bàn picking và vị trí bóc tối đa | Theo CAD |

## 5. Tiêu chí đánh giá

Chỉ đếm việc xong trong kỳ. Phần trừ hao tính theo chu trình **nhanh nhất**, vì chu trình dài nhất sẽ dài ra khi quá tải.

| Tiêu chí | ĐẠT khi |
|---|---|
| Đầu ra khu lưu trữ (khi có `storage_out_units_per_day`) | lọ ra ≥ yêu cầu × số ngày − 1 rack đang dùng dở mỗi bàn − phần thiếu của ngày 1 (khởi động: rack, Kho 04 và trạm còn trống) |
| Picking + đóng gói đóng đủ số lọ | lọ đóng gói ≥ yêu cầu × số ngày − 1 thùng đang đóng dở mỗi trạm − phần thiếu của ngày 1 (khởi động) |
| Bóc thùng sau sorting: thùng bóc vào tote | ≥ thùng cần bóc − (thùng đến trong chu trình nhanh nhất cuối kỳ + 1 thùng mỗi nhánh) |
| Bóc thùng sau xuất kho: pallet kéo khỏi cổng | ≥ lệnh kế hoạch − số lệnh đặt trong chu trình nhanh nhất cuối kỳ − 1. Trong mô phỏng tổng (sheet M4): so với số pallet kho đã thật sự đưa ra cổng, vì lệnh kho chưa đưa ra cổng lúc hết kỳ thuộc Module 2 |
| Bóc thùng sau xuất kho: thùng của pallet kho bóc vào tote (việc lấy lọ theo kịp việc hạ thùng) | ≥ số thùng đã hạ tới trạm lấy lọ − số chỗ chờ trước trạm (3 × 24). Việc pallet có được kéo kịp hay không đã nằm ở tiêu chí kéo pallet |
| Pallet hoàn đẩy vào cổng | ≥ số pallet đã bắt đầu − số pallet bắt đầu trong chu trình P95 cuối kỳ |
| Thùng chờ ở đầu nhánh sorting, pallet kho chờ kéo, đơn picking tồn cuối ca | Không tăng dần: TB nửa sau ≤ TB nửa đầu + 1 (bỏ ngày 1) |
| Cổng chờ kéo, kho phải giữ pallet | THAM KHẢO |

Hiệu suất công nhân (mục D): khu bóc thùng sau xuất kho có 1 dòng gộp (trung bình theo số người) và 2 dòng chi tiết cho việc kéo pallet + hạ thùng và việc lấy lọ vào tote.

## 6. Số liệu bàn giao cho các module khác

Mục F của báo cáo:

| Số liệu | Dùng cho Module 2 |
|---|---|
| Thời gian cổng chờ khu bóc thùng sau xuất kho kéo pallet | `gate_clear_s` |
| Thời gian hạ thùng pallet xuất tạm | `partial_return_after_s` |

Thêm vào đó là số thùng chờ tối đa ở đầu nhánh sorting (khu bóc thùng sau sorting), dùng cho Module 3.

## 7. Điểm cần biết trong code mô hình tổng

- **Khu picking + đóng gói không có nhu cầu đơn hàng trong mô hình tổng.** Khu làm liên tục, và rack hàng lấy từ Kho 04 không giới hạn (rack trống được xoay vòng). Khi chạy liên tục, khu đóng khoảng 20.000 thùng/ca, nhiều hơn lượng hai khu bóc thùng đưa vào (khoảng 12.900). AGV picking khi đó chiếm mạng đường và làm AGV khu bóc thùng sau xuất kho chậm lại. Vì vậy module đặt nhu cầu (`storage_out_units_per_day` hoặc cân bằng vật tư).
- **Sạc đầu ca phải đánh thức nhóm AGV.** Sau khi kết thúc các lượt sạc đầu ca, phải gọi `pool.wake_all()` như `controller.main`. Nếu thiếu, các trạm đang chờ AGV sẽ chờ mãi; module từng gặp lỗi này, khu picking dừng từ ca 2.
- **Rack của hai khu bóc thùng nhỏ.** Mỗi rack chỉ 8 thùng, nên AGV đổi rack thường xuyên; công nhân phải chờ AGV một phần thời gian.

## 8. Cách chạy

- Báo cáo nhanh: chạy `25-Van-Chuyen-Bao-Cao.cmd`, khoảng 7 phút cho 10 ca. Kết quả ở `reports/van_chuyen/`.
- Xem 3D: chạy `26-Van-Chuyen-Xem-3D.cmd`.
  - Mặc định hiển thị **tầng 1** (`view_floor`), tua ×10, chạy 1 ca (`view_days`). Mô phỏng vẫn chạy đủ 4 tầng; các tầng bố trí giống nhau.
  - Cảnh một tầng có khoảng 1.570 model, Gazebo dùng khoảng 10 GB. Cảnh cả 4 tầng (`view_floor: 0`) có khoảng 5.400 model, không nạp nổi với 16 GB RAM (WSL giới hạn 11 GB).
  - Thùng và pallet dùng chung giữa các tầng chỉ hiện khi đang ở tầng được xem.
  - Mô phỏng chỉ bắt đầu khi Gazebo đã dựng xong cảnh (`wait_scene_loaded.sh`). Nếu GUI nhận cập nhật trong lúc đang nạp, cảnh có thể trống mãi; mô hình tổng tránh việc này bằng phím ENTER trong `run.sh`.
  - Đóng cửa sổ Gazebo để dừng. Báo cáo của phần đã chạy được ghi vào `reports/van_chuyen/xem-3d/`.
  - Cảnh được lấy nguyên từ `warehouse.sdf`, cùng tên và tọa độ model. Bài kiểm thử `test_scene_is_a_verbatim_subset_of_the_full_scene` xác nhận điều này.
- WSL: chạy `bash modules/van_chuyen/run-van_chuyen.sh [view]`.
- Dựng lại Excel không chạy lại mô phỏng: `python3 run_van_chuyen.py --report-only`.
- Kiểm thử: `python3 -m unittest test_van_chuyen -v`.
