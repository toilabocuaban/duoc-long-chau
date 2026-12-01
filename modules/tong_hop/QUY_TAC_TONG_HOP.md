# Mô phỏng tổng: 4 module chạy cùng nhau

## Tên khu

Báo cáo, config và tài liệu dùng tên khu dưới đây (bảng tên: `modules/ten_khu.py`). Mã cũ chỉ còn trong code, tên khoá config và file kết quả JSON; báo cáo dựng từ kết quả cũ (`--report-only`) cũng được đổi sang tên mới.

| Tên khu | Mã trong code |
|---|---|
| Khu bóc thùng sau sorting | U1 |
| Khu bóc thùng sau xuất kho tự động: gộp 1 khu, công nhân gộp chung, gồm việc **kéo pallet + hạ thùng** và việc **lấy lọ vào tote** | Zone 05 (Z05) + U2 |
| Khu picking + đóng gói thành phẩm | P1 |

## 1. Cách ghép

Mô phỏng tổng chạy `controller.main` của mô hình toàn nhà máy. Các khâu nối với nhau bằng chính code mà từng module đã dùng, và **không còn điểm bàn giao giả lập** nào:

| Bàn giao | Khi chạy riêng module | Trong mô phỏng tổng |
|---|---|---|
| Docking → Kho | Khâu sau lấy pallet ngay / pallet đến đều | Pallet thật vào 8 ô buffer, xe nâng kho lấy đi. Xe nâng tay dock và xe nâng kho dùng chung lối đi |
| Docking → Sorting | Vị trí cấp băng giải phóng ngay / pallet đến đều | Pallet thật trên 8 vị trí, 2 công nhân bốc |
| Kho → khu bóc thùng sau xuất kho | Khu bóc thùng kéo pallet sau 40 s / pallet lên cổng khi có chỗ | Pallet thật ra cổng tầng, công nhân khu bóc thùng sau xuất kho kéo bằng xe nâng tay |
| Khu bóc thùng sau xuất kho → Kho (hoàn) | Pallet hoàn đến đều / thang lấy sau 30 s | Pallet hoàn thật đẩy vào cổng, đi ngược thang xuất và shuttle về kệ |
| Sorting → khu bóc thùng sau sorting | Thùng rời module ở đầu nhánh / thùng xuất hiện ở đầu nhánh | Thùng thật chạy băng tải, xoắn ốc tới trạm bóc thùng |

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
| `view_floor` | Xem 3D: 0 = dựng cả 4 tầng khu 4 tầng (mặc định). 1..4 = chỉ dựng đủ tầng đó |
| `view_ty_le_hang_moi_tang` | Xem 3D, `view_floor` = 0: tỉ lệ model thùng / hộp thuốc khu 4 tầng được vẽ trong mỗi nhóm (0.08) |
| `view_ty_le_thung_dock_sorting` | Xem 3D: tỉ lệ model thùng được vẽ ở dock (374) và băng tải sorting (480) (0.3) |
| `view_gop_cong_nhan` | Xem 3D: true = mỗi công nhân là 1 model (thân, tay, chân gộp; đi lại và mang hàng như cũ nhưng không cúi, không vung tay chân), 144 model thay vì 576. false = 4 model cử động riêng |

Số người / thiết bị đặt được trong file config module và có tác dụng cả trong lần chạy tổng: AGV mỗi tầng, công nhân kéo pallet + hạ thùng, vị trí bóc pallet, số người / trạm của ba khu 4 tầng (`van_chuyen_config.json`), vị trí cấp băng và công nhân bốc hàng lẻ (`sorting_config.json`, `spot_count`, `operator_count`), cửa dock và công nhân dock (`docking_config.json`). Giới hạn theo bản vẽ: `modules/bo_tri.py`. Ô buffer dock (`even/odd_buffer_count`), shuttle, thang, xe nâng kho vẫn theo CAD. Báo cáo ghi lại giá trị đã dùng ở sheet Thong_So (kèm ý nghĩa) và số người / thiết bị thực tế ở sheet Nguon_Luc.

Đổi thông số một module cho riêng một lần chạy tổng: `python3 run_tong_hop.py --set van_chuyen.u2_cartons_per_rack=16`.

## 3. Quyết định khi làm module, nay nằm trong code dùng chung

| Quyết định | Vị trí | Bật bằng |
|---|---|---|
| Pallet lẻ >10 thùng/SKU đi buffer kho, làm đủ bước như pallet chẵn. Giới hạn pallet/ngày của luồng kho và luồng lẻ tự cộng/trừ theo | `controller.py` (`truck_dock_loop`, `apply_gt10_destination`) | `odd_gt10_destination: "kho"` (docking_config) |
| Công nhân dock nhận xe theo thứ tự đến (FIFO) | `dock_flow.acquire_primary` | Luôn bật |
| Lệnh xuất kho rải đều trong ca | `controller.requests` | `outbound_schedule: "even"` (mô phỏng tổng tự đặt) |
| Nhu cầu khu picking + đóng gói | `controller.p1_operator_cycle` | `p1_cartons_per_station_per_shift` (van_chuyen_config) |
| Pallet tồn đầu kỳ không nằm trong phép quét va chạm của xe nâng | `controller.floor_pallet_names` | Luôn bật |
| Đánh thức nhóm AGV sau khi sạc đầu ca | `controller.main` (đã có) | Luôn bật |

`config.json` vẫn giữ mặc định cũ (`odd_gt10_destination` = sorting, chưa có `outbound_schedule`, không có nhu cầu khu picking + đóng gói). Vì vậy `run.sh` của mô hình tổng gốc chạy như trước, trừ 3 dòng "luôn bật" ở trên.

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
| **ĐẠT** | Tồn cuối ca không tăng dần **và** đầu ra ≥ 98% kế hoạch. "Không tăng dần" = đường xu hướng (bình phương nhỏ nhất) của tồn cuối ca qua các ngày ổn định (bỏ ngày 1) tăng không quá max(5, 5% kế hoạch một ca) trong cả kỳ. Hàng chờ dao động lên xuống (ví dụ 0–20 thùng ở đầu nhánh sorting) không bị tính là tăng dần. Phần thiếu tới 2% là hàng dở dang cuối kỳ: các module chạy riêng đều đạt 99,3–99,8% |
| **THIẾU ĐẦU VÀO** | Khâu theo kịp phần được giao, nhưng khâu trước giao thiếu |
| **KHÔNG ĐẠT** | Tồn tăng dần, hoặc đầu ra thiếu trong khi đầu vào đủ |

Cột "Chạy riêng" lấy kết quả mới nhất của module chạy độc lập (`reports/<module>/ket_qua_*.json`), quy về cùng số ca. Cột này được đọc lúc xuất báo cáo, nên sau khi chạy lại một module chỉ cần `--report-only` là cập nhật. Khâu nào giảm hơn 2% so với chạy riêng thì đó là ảnh hưởng của việc ghép.

## 5. Kết quả

| File | Nội dung |
|---|---|
| `reports/tong_hop/Bao_Cao_Tong_Hop_Moi_Nhat.xlsx` | **Tong_Quan** (tổng quan khi chạy tích hợp): tóm tắt 12 khâu, kết luận chung, bảng chỉ tiêu ĐẠT / không đạt của từng module, bàn giao giữa các module đo thực. **M1_Docking, M2_Kho_Tu_Dong, M3_Sorting, M4_Van_Chuyen**: đúng sheet Tong_Quan của báo cáo module chạy riêng (vẽ bằng chính `report_<module>._overview`, cùng tiêu chí ĐẠT), số liệu lấy từ lần chạy tích hợp: `module_views.py` ghi lại trong lúc chạy những gì sự kiện không có (cửa dock của từng pallet, lúc xe có người dỡ, quãng đường băng của từng thùng, các pha hoàn pallet của khu bóc thùng sau xuất kho, mẫu tồn kho / ô buffer / hàng chờ mỗi 60 giây) rồi gọi `summarize()` của từng module. Dòng "Khâu sau" ở mục A ghi "chạy thật" vì khâu sau không còn là giả định. **Cong_Doan**: kế hoạch và kết quả từng khâu so với chạy riêng. Theo_Ngay, Nguon_Luc (khu bóc thùng sau xuất kho: 1 dòng gộp + 2 dòng việc kéo pallet + hạ thùng / lấy lọ vào tote), Thong_So, Gia_Dinh_Gioi_Han. Tên khu theo `modules/ten_khu.py` (mục "Tên khu" bên dưới) |
| `reports/tong_hop/chi_tiet_mo_hinh_tong/reports/` | Báo cáo chi tiết gốc của mô hình tổng (report_exporter.py, nhiều sheet) |
| `reports/tong_hop/kich-ban-rack-U2-16/` | Kịch bản rack khu bóc thùng sau xuất kho = 16 thùng |

## 6. Cách chạy

- Windows: chạy `29-Tong-Hop-Bao-Cao.cmd`. 10 ca mất khoảng 15 phút.
- Ubuntu: chạy `bash modules/tong_hop/run-tong_hop.sh`, hoặc `python3 run_tong_hop.py [--days N] [--set module.khoa=gia_tri]`.
- Dựng lại Excel không chạy lại mô phỏng: `python3 run_tong_hop.py --report-only [--out thư_mục]`.
- **3D toàn nhà máy:** chạy `31-Tong-Hop-Xem-3D.cmd` (Ubuntu: `bash modules/tong_hop/run-tong_hop.sh view`). Bước 1: `build_tong_hop_world.py` dựng `tong_hop.sdf` từ `warehouse.sdf`, giữ nguyên tên và tọa độ model. Cảnh đủ cả nhà máy có 6.157 model. Gazebo tốn khoảng 6,5 MB RAM cho mỗi model (server 3 MB + cửa sổ 3,5 MB), dù là mesh hay khối hộp, nên cảnh đủ cần trên 40 GB. 3.680 model trong đó là thùng và hộp thuốc của khu 4 tầng. Cảnh 3D dựng cả 4 tầng với mọi trạm, công nhân, AGV, rack, xe đẩy và kệ Kho 04, nhưng chỉ vẽ một phần thùng / hộp thuốc của mỗi nhóm (`view_ty_le_hang_moi_tang` = 0.08: 1 trên 8 hộp của 1 rack, 2 trên 20 thùng của 1 xe đẩy picking, 19 trên 240 thùng khu bóc thùng sau xuất kho của 1 tầng) và 30% thùng của dock và băng tải sorting (`view_ty_le_thung_dock_sorting`). Mỗi công nhân là 1 model thay vì 4 (`view_gop_cong_nhan`). Cảnh còn khoảng 1.830 model, cần khoảng 12 GB. Mức cũ (0.15, vẽ hết thùng dock / sorting: khoảng 3.000 model, 20 GB) làm máy 32 GB đứng hình vì Windows chỉ còn khoảng 8 GB. Thùng / hộp không được vẽ vẫn được mô phỏng và tính vào báo cáo. `view_floor` = 1..4 trở lại cảnh cũ: dựng đủ 1 tầng (thùng dock / sorting vẫn theo `view_ty_le_thung_dock_sorting`). Bước 2: Gazebo mở cảnh, `run_tong_hop.py --view` chạy cùng mô hình như bản chạy nhanh, tua x10, vẫn tính đủ 4 tầng, nhưng chỉ gửi tư thế cho model có trong cảnh. Đóng cửa sổ Gazebo để dừng. Báo cáo phần đã chạy nằm ở `reports/tong_hop/xem-3d/`.
- Xem 3D riêng từng khu: file 22, 26, 27, 28. Các cảnh này dùng cùng tọa độ với cảnh tổng.
