# Module 4 — Vận chuyển khu 4 tầng: quy định và quy tắc mô phỏng

Module này gồm AGV chạy các lộ tuyến a–f trong khu 4 tầng, Zone 05 (kéo và bóc pallet từ kho), trạm unpack U1 và U2, và trạm picking/đóng gói P1. Theo quyết định ngày 2026-11-28, công nhân unpack và đóng gói được gộp vào module này.

## 1. Phạm vi và điểm bàn giao

| Điểm | Phía trước | Phía sau |
|---|---|---|
| Thùng lẻ đến đầu nhánh sorting (`*U632`) của tầng | Module 3 | Module 4 (công nhân U1) |
| Pallet kho nằm trên cổng xuất tầng (cổng của thang xuất 1 hoặc 2) | Module 2 | Module 4 (Zone 05 kéo bằng xe nâng tay) |
| Pallet hoàn (xuất tạm) được đẩy vào cổng xuất tầng | Module 4 | Module 2 (thang xuất đưa về kệ) |
| Thùng đã đóng gói tại P1 | Module 4 | Ngoài phạm vi (xuất hàng) |

## 2. Dùng lại code mô hình tổng

Module nạp `controller.py` như thư viện và chạy nguyên các phần sau:

| Phần | Code gốc |
|---|---|
| U1: mở thùng, lấy hộp đặt vào tote trên rack, bỏ thùng rỗng vào trolley | `carton_trip` (phần sau băng), `u1_operator_cycle` |
| U1: rack đủ `u1_cartons_per_rack` thùng → AGV đổi rack; trolley đủ `trolley_capacity` thùng → AGV đổi trolley | `u1_agv_swap_cycle`, `u1_trolley_swap_cycle`, `rack_swap`, `trolley_exchange` |
| Zone 05: kéo pallet khỏi cổng bằng xe nâng tay theo hành lang x = −2,95 | `_z05_pull_from_gate`, `_z05_jack_transfer` |
| Zone 05: bóc pallet, mang từng thùng tới trạm U2 còn chỗ (tối đa `u2_staging_capacity` thùng chờ / trạm) | `z05_unpack_pallet`, `z05_worker_loop` |
| U2: bóc thùng vào tote trên rack, AGV U2 đổi rack/trolley | `u2_carton_trip`, `u2_agv_swap_cycle`, `u2_trolley_swap_cycle` |
| P1: lấy thùng rỗng từ trolley, lấy hộp từ rack, đóng gói; AGV mang rack hàng (Kho 04) và trolley thùng rỗng (Khu 06) | `p1_station_loop`, `p1_agv_rack_swap_cycle`, `p1_agv_trolley_swap_cycle` |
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
| a + b | `UNP-U1T`, `UNP-U2T` | Mang trolley chứa thùng rỗng đã đầy từ trạm unpack về Khu 06 tập kết (b), rồi mang trolley trống ra trạm (a) |
| c + d | `UNP-U1R`, `UNP-U2R` | Mang rack tote đầy từ trạm unpack về Kho 04 lưu trữ (d), rồi mang rack tote trống ra trạm (c) |
| e | `PK-P1R` | Cất rack trống của P1 vào Kho 04 và mang rack tote có hàng từ Kho 04 ra bàn picking |
| f | `PK-P1T` | Đưa trolley trống của P1 về Khu 06 và mang trolley chứa thùng rỗng ra bàn picking |

Mỗi nhiệm vụ đổi gồm cả 2 chiều nên được đếm là 1 chuyến. Thời gian chu trình tính từ lúc AGV nhận lệnh đến khi về vị trí chờ.

## 4. Đầu vào (`van_chuyen_config.json`)

| Khoá | Mặc định | Nguồn |
|---|---|---|
| `units_per_carton` | 80 | Số hộp/lọ trong 1 thùng, 1 rack = 8 tote. U1/U2 cộng thời gian lấy cho mỗi lọ; khi `units_per_pack_carton` = null, P1 = (số lọ + 2) × 0,72 × `p1_pick_box_s`. Cảnh 3D vẫn vẽ 1 hộp, công nhân đứng tại bàn trong thời gian của các lọ còn lại |
| `storage_out_units_per_day` | 800.000 | Lọ/ngày đưa từ Kho 04 ra bàn picking (lộ tuyến e) và đóng gói. Nhu cầu P1 = làm tròn lên (yêu cầu ÷ lọ/thùng đóng gói ÷ 56 trạm). Đầu vào khu lưu trữ (lộ tuyến d) được đếm riêng, chưa liên kết |
| `units_per_pack_carton` | 50 | Số lọ đóng vào 1 thùng tại trạm picking. Rack trên bàn = 8 tote × `units_per_carton` lọ; hết giữa chừng thì đổi rack rồi lấy tiếp |
| `p1_pack_unit_s` | 0,5 s | Lấy và đóng 1 lọ |
| `p1_carton_handle_s` | 17,3 s | Mỗi thùng: lấy thùng rỗng + đặt thùng xong sang bên (giữ giá trị mô hình cũ) |
| `loose_cartons_per_shift` | 3.560 | Đầu ra Module 3: 120 pallet × 28–34 thùng |
| `outbound_full_per_shift` / `partial_every` | 300 / 5 | 375 lệnh/ca, giống Module 2 |
| `z05_cartons_per_pallet` / `z05_partial_unpack_cartons` | 30 / 20 | config.json |
| `return_gate_takeaway_s` | 30 s | Giả định: thang xuất lấy pallet hoàn khỏi cổng |
| `p1_cartons_per_station_per_shift` | 230 | **Giả định cân bằng vật tư**: số hộp U1 + U2 đưa vào Kho 04 mỗi ca (khoảng 2.500 + 10.400 = 12.900) ÷ 56 trạm. null = P1 làm liên tục như mô hình tổng (đo năng lực tối đa) |
| `u1_cartons_per_rack`, `u2_cartons_per_rack` | null (= 8) | Kịch bản sức chứa rack. Chỉ dùng khi chạy nhanh, vì cảnh 3D chỉ có model hộp thuốc cho 8 thùng/rack |
| Thời gian U1/U2/P1, vận tốc AGV, đi bộ | config.json | |
| `u2_open_carton_s`, `u2_pick_box_s` | 1,2 s / 1,5 s | Chu trình unpack U2 giống U1 (module này khác config.json: 0,6 s / 0,7 s) |

Các thông số **cố định theo cảnh 3D**, chỉ đổi được trong `config.json` vì gắn với số model:

| Thông số | Giá trị |
|---|---|
| Thùng / rack P1 | 8 |
| Sức chứa trolley | 20 |
| Model hộp / thùng (cảnh 3D; thời gian tính theo `units_per_carton`) | 1 |
| Số AGV mỗi tầng (U1 / U2 / P1) | 2 / 2 / 6 |
| Số trạm và công nhân | Theo CAD |

## 5. Tiêu chí đánh giá

Chỉ đếm việc xong trong kỳ. Phần trừ hao tính theo chu trình **nhanh nhất**, vì chu trình dài nhất sẽ dài ra khi quá tải.

| Tiêu chí | ĐẠT khi |
|---|---|
| Đầu ra khu lưu trữ (khi có `storage_out_units_per_day`) | lọ ra ≥ yêu cầu × số ngày − 1 rack đang dùng dở mỗi bàn |
| P1 đóng đủ số lọ | lọ đóng gói ≥ yêu cầu × số ngày − 1 thùng đang đóng dở mỗi trạm |
| U1 bóc thùng vào tote | ≥ thùng cần bóc − (thùng đến trong chu trình nhanh nhất cuối kỳ + 1 thùng mỗi nhánh) |
| Zone 05 kéo pallet khỏi cổng | ≥ lệnh kế hoạch − số lệnh đặt trong chu trình nhanh nhất cuối kỳ − 1 |
| U2 bóc thùng của pallet kho (U2 theo kịp Zone 05) | ≥ số thùng đã giao tới trạm U2 − số chỗ chờ trước trạm (3 × 24). Việc pallet có được kéo kịp hay không đã nằm ở tiêu chí Zone 05 |
| Pallet hoàn đẩy vào cổng | ≥ số pallet đã bắt đầu − số pallet bắt đầu trong chu trình P95 cuối kỳ |
| Thùng chờ U1, pallet chờ Zone 05 và đơn P1 tồn cuối ca | Không tăng dần: TB nửa sau ≤ TB nửa đầu + 1 (bỏ ngày 1) |
| Cổng chờ kéo, kho phải giữ pallet | THAM KHẢO |

## 6. Số liệu bàn giao cho các module khác

Mục F của báo cáo:

| Số liệu | Dùng cho Module 2 |
|---|---|
| Thời gian cổng chờ Zone 05 kéo | `gate_clear_s` |
| Thời gian bóc pallet xuất tạm | `partial_return_after_s` |

Thêm vào đó là số thùng chờ tối đa ở đầu nhánh U1, dùng cho Module 3.

## 7. Điểm cần biết trong code mô hình tổng

- **P1 không có nhu cầu đơn hàng.** P1 làm liên tục, và rack hàng lấy từ Kho 04 không giới hạn (rack trống được xoay vòng). Khi chạy liên tục, P1 đóng khoảng 20.000 thùng/ca, nhiều hơn lượng U1 + U2 đưa vào (khoảng 12.900). AGV P1 khi đó chiếm mạng đường và làm AGV U2 chậm lại. Vì vậy module mặc định dùng nhu cầu theo cân bằng vật tư.
- **Sạc đầu ca phải đánh thức nhóm AGV.** Sau khi kết thúc các lượt sạc đầu ca, phải gọi `pool.wake_all()` như `controller.main`. Nếu thiếu, các trạm đang chờ AGV sẽ chờ mãi; module từng gặp lỗi này, P1 dừng từ ca 2.
- **Rack U1/U2 nhỏ.** Mỗi rack chỉ 8 thùng × 1 hộp, nên AGV đổi rack rất thường xuyên. Công nhân U2 phải chờ AGV phần lớn thời gian.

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
