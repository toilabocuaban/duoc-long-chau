# Mô phỏng tổng: 4 module chạy cùng nhau

## 1. Cách ghép

Mô phỏng tổng chạy `controller.main` của mô hình toàn nhà máy. Các khâu nối với nhau bằng chính code mà từng module đã dùng, và **không còn điểm bàn giao giả lập** nào:

| Bàn giao | Khi chạy riêng module | Trong mô phỏng tổng |
|---|---|---|
| Docking → Kho | Khâu sau lấy pallet ngay / pallet đến đều | Pallet thật vào 8 ô buffer, xe nâng kho lấy đi. Xe nâng tay dock và xe nâng kho dùng chung lối đi |
| Docking → Sorting | Vị trí cấp băng giải phóng ngay / pallet đến đều | Pallet thật trên 8 vị trí, 2 công nhân bốc |
| Kho → Zone 05 | Zone 05 kéo pallet sau 40 s / pallet lên cổng khi có chỗ | Pallet thật ra cổng tầng, công nhân Zone 05 kéo bằng xe nâng tay |
| Zone 05 → Kho (hoàn) | Pallet hoàn đến đều / thang lấy sau 30 s | Pallet hoàn thật đẩy vào cổng, đi ngược thang xuất và shuttle về kệ |
| Sorting → U1 | Thùng rời module ở đầu nhánh / thùng xuất hiện ở đầu nhánh | Thùng thật chạy băng tải, xoắn ốc tới U1 |

## 2. Thông số: một nguồn duy nhất

`run_tong_hop.py` đọc 4 file `docking_config.json`, `kho_config.json`, `sorting_config.json`, `van_chuyen_config.json` rồi đưa vào `controller.py`. Sửa thông số ở module nào thì lần chạy tổng dùng theo.

`tong_hop_config.json` chỉ chứa các thông số của riêng lần chạy tổng:

| Khoá | Ý nghĩa |
|---|---|
| `days` | Số ca chạy |
| `step_dt` | 0,25 s |
| `seed` | Hạt ngẫu nhiên |
| `dat_nguong_dap_ung` | Ngưỡng đáp ứng để chấm ĐẠT (98%) |
| `view_days`, `view_speed_multiplier` | Xem 3D: số ca (1) và tốc độ tua (x10, 1 ca 8 giờ ≈ 48 phút) |
| `view_floor` | Xem 3D: tầng của khu 4 tầng được dựng đủ (1). 0 = cả 4 tầng, cần trên 16 GB RAM |

Đổi thông số một module cho riêng một lần chạy tổng: `python3 run_tong_hop.py --set van_chuyen.u2_cartons_per_rack=16`.

## 3. Quyết định khi làm module, nay nằm trong code dùng chung

| Quyết định | Vị trí | Bật bằng |
|---|---|---|
| Pallet lẻ >10 thùng/SKU đi buffer kho, làm đủ bước như pallet chẵn. Giới hạn pallet/ngày của luồng kho và luồng lẻ tự cộng/trừ theo | `controller.py` (`truck_dock_loop`, `apply_gt10_destination`) | `odd_gt10_destination: "kho"` (docking_config) |
| Công nhân dock nhận xe theo thứ tự đến (FIFO) | `dock_flow.acquire_primary` | Luôn bật |
| Lệnh xuất kho rải đều trong ca | `controller.requests` | `outbound_schedule: "even"` (mô phỏng tổng tự đặt) |
| Nhu cầu đóng gói P1 | `controller.p1_operator_cycle` | `p1_cartons_per_station_per_shift` (van_chuyen_config) |
| Pallet tồn đầu kỳ không nằm trong phép quét va chạm của xe nâng | `controller.floor_pallet_names` | Luôn bật |
| Đánh thức nhóm AGV sau khi sạc đầu ca | `controller.main` (đã có) | Luôn bật |

`config.json` vẫn giữ mặc định cũ (`odd_gt10_destination` = sorting, chưa có `outbound_schedule`, không có nhu cầu P1). Vì vậy `run.sh` của mô hình tổng gốc chạy như trước, trừ 3 dòng "luôn bật" ở trên.

## 4. Chấm điểm từng khâu

Mỗi khâu có các đại lượng sau, đo trong cùng một lần chạy:

| Đại lượng | Ý nghĩa |
|---|---|
| Kế hoạch | Theo cấu hình module |
| Đầu vào thực | Phần khâu trước giao |
| Đầu ra thực | Phần khâu này làm xong |
| Tồn cuối ca | Đã vào khâu nhưng chưa xong lúc hết ca |

Kết quả chấm:

| Kết quả | Khi nào |
|---|---|
| **ĐẠT** | Tồn cuối ca không tăng dần **và** đầu ra ≥ 98% kế hoạch. "Không tăng dần" = đường xu hướng (bình phương nhỏ nhất) của tồn cuối ca qua các ngày ổn định (bỏ ngày 1) tăng không quá max(5, 5% kế hoạch một ca) trong cả kỳ. Hàng chờ dao động lên xuống (ví dụ 0–20 thùng ở U1) không bị tính là tăng dần. Phần thiếu tới 2% là hàng dở dang cuối kỳ: các module chạy riêng đều đạt 99,3–99,8% |
| **THIẾU ĐẦU VÀO** | Khâu theo kịp phần được giao, nhưng khâu trước giao thiếu |
| **KHÔNG ĐẠT** | Tồn tăng dần, hoặc đầu ra thiếu trong khi đầu vào đủ |

Cột "Chạy riêng" lấy kết quả mới nhất của module chạy độc lập (`reports/<module>/ket_qua_*.json`), quy về cùng số ca. Cột này được đọc lúc xuất báo cáo, nên sau khi chạy lại một module chỉ cần `--report-only` là cập nhật. Khâu nào giảm hơn 2% so với chạy riêng thì đó là ảnh hưởng của việc ghép.

## 5. Kết quả

| File | Nội dung |
|---|---|
| `reports/tong_hop/Bao_Cao_Tong_Hop_Moi_Nhat.xlsx` | Tong_Quan (kế hoạch, từng khâu, bàn giao đo thực, kết luận), Theo_Ngay, Nguon_Luc, Thong_So, Gia_Dinh_Gioi_Han |
| `reports/tong_hop/chi_tiet_mo_hinh_tong/reports/` | Báo cáo chi tiết gốc của mô hình tổng (report_exporter.py, nhiều sheet) |
| `reports/tong_hop/kich-ban-rack-U2-16/` | Kịch bản rack U2 = 16 thùng |

## 6. Cách chạy

- Windows: chạy `29-Tong-Hop-Bao-Cao.cmd`. 10 ca mất khoảng 15 phút.
- Ubuntu: chạy `bash modules/tong_hop/run-tong_hop.sh`, hoặc `python3 run_tong_hop.py [--days N] [--set module.khoa=gia_tri]`.
- Dựng lại Excel không chạy lại mô phỏng: `python3 run_tong_hop.py --report-only [--out thư_mục]`.
- **3D toàn nhà máy:** chạy `31-Tong-Hop-Xem-3D.cmd` (Ubuntu: `bash modules/tong_hop/run-tong_hop.sh view`). Bước 1: `build_tong_hop_world.py` dựng `tong_hop.sdf` từ `warehouse.sdf`, giữ nguyên tên và tọa độ model. Cảnh đủ cả nhà máy có khoảng 6.200 model, không nạp nổi trên máy 16 GB. Vì 4 tầng giống nhau, cảnh chỉ dựng đủ 1 tầng (`view_floor`): trạm, công nhân, AGV, rack, thùng, hộp thuốc. Vỏ nhà, băng tải, xoắn ốc và cổng xuất của cả 4 tầng vẫn có. Cảnh còn khoảng 2.600 model. Bước 2: Gazebo mở cảnh, `run_tong_hop.py --view` chạy cùng mô hình như bản chạy nhanh, tua x10, vẫn tính đủ 4 tầng, nhưng chỉ gửi tư thế cho model có trong cảnh. Đóng cửa sổ Gazebo để dừng. Báo cáo phần đã chạy nằm ở `reports/tong_hop/xem-3d/`.
- Xem 3D riêng từng khu: file 22, 26, 27, 28. Các cảnh này dùng cùng tọa độ với cảnh tổng.
