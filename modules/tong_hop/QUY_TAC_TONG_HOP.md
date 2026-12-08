# Mô phỏng tổng: 4 module chạy cùng nhau

## Cơ sở đánh giá đã chốt ngày 01/12/2026

- Báo cáo thông số dùng `equipment_specs.json` và snapshot `model_specs`/`base_config_snapshot` trong kết quả từng lần chạy. Rack 1200×800×1700 mm, 4 tầng, 8 tote; tote hình học đã sửa theo GP 600×400×300 mm (xoay trên mặt kệ để vừa khung); trolley 1200×800×1700 mm. Sức chứa tính toán: trolley thùng rỗng (U1, U2, P1) 64 thùng (`trolley_capacity`), trolley thành phẩm 64 thùng (`finished_trolley_capacity`); cảnh 3D chỉ vẽ tối đa 20 thùng trên một trolley (5 tầng × 2×2) vì 64 thùng 400×300×250 mm không vừa kích thước trolley này. Người dùng chọn giữ kích thước trolley và chỉ đổi số liệu (08/12/2026). Các giá trị tải trọng định mức là giới hạn cấu hình thiết bị, không phải phép đo khối lượng tải thực của từng SKU.
- Hệ chuyển hướng nhánh sorting đã có tốc độ riêng `diverter_speed_mps` = 1 m/s, nâng 0,3 s và hạ 0,3 s. Thời gian hạ là giả định đối xứng do GP chỉ nêu thời gian nâng. Mỗi nhánh có khoá phục vụ độc lập; thời gian chu trình được tính vào thời gian vận chuyển, không chỉ hiển thị trong Excel. Không thay đổi tốc độ của đoạn băng thẳng hoặc xoắn ốc.

- Khu unpack sau xuất kho: **1 AGV Forklift + 1 trụ sạc riêng mỗi tầng**, tổng 4 xe + 4 trụ. Trong mô phỏng tổng, xe dùng chung cho hai cổng của tầng, chuyển pallet tới unpack và hoàn pallet dư; công nhân chỉ hạ/chuyển thùng, không kéo pallet. `pallet_agv.py` dùng khoá tài nguyên riêng theo tầng, không dùng khoá công nhân. Các module chạy riêng vẫn cần cập nhật tương ứng; kết quả chạy riêng cũ không đại diện phương án AGV này.
- AGV unpack dùng tốc độ vận hành **1 m/s theo file người dùng đã sửa**, thời lượng chạy 8 giờ và sạc 3 giờ. U1 vận hành 0,9 m/s; giới hạn thiết bị Latent là 2 m/s. Mô hình pin hiện là giả định tiêu hao tuyến tính theo thời gian chuyển động, sạc khi đã dùng 80% thời lượng; trụ sạc đặt tại vị trí đỗ xe nâng tay cũ để dựng cảnh. Cần kiểm tra vị trí đỗ/sạc trong layout trước khi coi là bố trí thi công.

### Cập nhật theo comment ngày 02/12/2026

- 400 pallet/ca, mỗi pallet đúng 30 thùng; xe chở 6 hoặc 7 pallet (180 hoặc 210 thùng), vẫn đúng 60 xe và 12.000 thùng/ca. Người dùng đã chấp thuận thay giả định 200 thùng cố định/xe. Luồng pallet lẻ loại 2 có đúng 120×30 = 3.600 thùng.
- `fefo_inventory.py` chọn pallet theo hạn dùng sớm nhất, rồi ngày nhập. Dữ liệu **giả lập được người dùng chấp thuận**: tuổi tồn đầu kỳ 0–5 ngày; hạn dùng 30–119 ngày kể từ ngày nhập. Pallet dư hoàn kho giữ nguyên lô/ngày nhập/hạn dùng. Pallet vật lý tái sử dụng cho lần nhập mới phải có lô mới. Ngày được tính theo lịch vận hành một ca 8 giờ/ngày. Không coi kết quả một ca là kiểm chứng mục tiêu lưu kho 5 ngày.
- `conveyor_usage.py` đo hợp các khoảng có ít nhất một thùng trên mỗi băng, chia thời gian ca. Không cộng thời gian của nhiều thùng chồng nhau và không coi tỷ lệ chia hàng là hiệu suất. Chỉ số này là mức chiếm dụng băng, không phải phần trăm công suất động cơ.
- OP Picking: đường đi tới trolley thùng rỗng và về vị trí thao tác (chừa tầm với 0,55 m), cộng đường vòng sau bàn tới trolley thành phẩm và trở lại (từ 08/12/2026, thay cho bước dịch sang bên 0,25 m). Tốc độ đi bộ 0,7 m/s. Thời gian này được tách **trong** 17,3 s xử lý thùng; chỉ cộng phần vượt nếu đường đi đòi hỏi lâu hơn, tránh tính trùng. Bản chạy nhanh ghi quãng đường và thời gian theo chu kỳ hoàn thành.
- Buffer báo mức chiếm dụng cao nhất = số ô có pallet lớn nhất / 8 ô, theo yêu cầu người dùng. Hộp thuốc đơn trong hình học là 70×147×200 mm; cụm 2×2 là 146×303×200 mm, không đánh đồng hai đối tượng.

- Pallet dư sau unpack hoàn qua **cửa giao nhận tại cùng tầng đang xuất**, dùng thang xuất để hoàn về tầng kệ, sau đó shuttle cất lại. Không đưa pallet dư về cửa nhập riêng tại tầng 1. Quyết định này khớp tuyến hoàn hiện có trong `_z05_return_partial_pallet`; thiết bị chuyển pallet tại khu unpack vẫn cần rà soát riêng theo GP.

- Sức chứa tham chiếu GP slide 48/50 là **10.368 vị trí** (2.304 vị trí pallet thấp và 8.064 vị trí pallet cao). Trong File 29 và File 31, số vị trí vận hành được tính từ các ô CAD 5.2 có tuyến shuttle đến, sau khi trừ ô đỗ shuttle. Khoá `suc_chua_kho_pallet` đặt thêm giới hạn trên. Báo cáo thể hiện cả số ô theo mặt bằng và sức chứa vận hành.
- Tọa độ hai thang nhập lấy từ CAD 5.2. Điểm hạ pallet, băng tải nhập và bàn đệm sử dụng khoảng cách tương đối của cụm thiết bị hiện hành. Tuyến shuttle nối hai cổng nhập qua các lối giữa dãy kệ, sử dụng các ô tiếp cận trực tiếp từ lối ngang. Tuyến kỹ thuật bên phải dành cho thang chuyển tầng và trạm sạc shuttle là giả định mô phỏng.
- Giữ **14 trạm picking/tầng, 56 trạm trên 4 tầng** theo yêu cầu người dùng để đánh giá năng lực. Đây là phương án đánh giá được chọn; GP gốc slide 80 có 30 trạm/tầng, 120 trạm tổng. Không tự tăng số trạm và không giảm mục tiêu 800.000 hộp/ngày để phù hợp số trạm hiện có.
- Các thông số và quy trình còn lại tiếp tục đối chiếu GP. Hai quyết định trên không có nghĩa các giả định thao tác, tồn đầu kỳ hoặc quy trình hiện tại đã được xác nhận đúng GP.
- Người dùng đã xác nhận giữ bộ giả định thao tác hiện tại: 80 hộp/thùng đầu vào, 50 hộp/thùng thành phẩm; mở thùng U1/U2 1,2 s; lấy hộp vào tote U1/U2 1,5 s/hộp; picking 0,5 s/hộp; xử lý thùng 17,3 s/thùng. Đây là giả định được chấp thuận để đánh giá, không phải thông số trích từ GP.
- `gp_reference.py` kiểm tra giới hạn cấu hình trước khi chạy tổng và lưu cơ sở đánh giá trong `co_so_gp` của JSON kết quả. Kiểm tra này không chứng nhận quy trình đã đúng GP. Kết quả cũ không được bổ sung cơ sở mới nếu chỉ xuất lại báo cáo.

## Tên khu

**Tên bắt buộc từ ngày 02/12/2026:** U1 = **unpack box sau sorting**; U2 = **unpack box sau xuất kho**; **Zone 5/Zone 05/Z05 gộp vào U2**, không trình bày thành một khu độc lập; P1 = **khu vực picking**. Áp dụng cho mọi sheet, tiêu đề, mô tả, nhóm công nhân và lộ tuyến trong báo cáo. Mã định danh thiết bị/công nhân và khóa dữ liệu vẫn giữ để truy vết.

Trong U2 có thể tách dòng công việc vận chuyển pallet/hạ thùng và unpack box, nhưng tất cả đều thuộc cùng khu **unpack box sau xuất kho**. Không cộng lặp nhân sự hoặc sản lượng khi gộp tên. Chỉ đánh giá Đạt/Không đạt ở đầu ra và hiệu suất công đoạn, không ở thông số thiết bị. Các bảng báo cáo phải có đường kẻ ô và khung ngoài.

Báo cáo, config và tài liệu dùng tên khu dưới đây (bảng tên: `modules/ten_khu.py`). Mã cũ chỉ còn trong code, tên khoá config và file kết quả JSON; báo cáo dựng từ kết quả cũ (`--report-only`) cũng được đổi sang tên mới.

| Tên khu | Mã trong code |
|---|---|
| unpack box sau sorting | U1 |
| unpack box sau xuất kho — gồm vận chuyển pallet/hạ thùng và unpack box | Zone 5 / Zone 05 (Z05) + U2 |
| khu vực picking | P1 |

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
| `days` | Số ca chạy (mặc định 3 từ 08/12/2026, trước đây 10). Với 3 ca, tiêu chí "tồn không tăng dần" (bỏ ngày 1) chỉ dựa trên ngày 2–3; cần kết luận chắc thì chạy thêm ca: `--days 10` |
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

- Windows: chạy `29-Tong-Hop-Bao-Cao.cmd` (WSL `run-tong_hop.sh`). Mặc định 3 ca. Có PyPy (`bash modules/tong_hop/cai_pypy.sh`, cài một lần vào `~/pypy` của WSL, không cần sudo) thì `run-tong_hop.sh` tự dùng PyPy; không có thì dùng python3. Ép dùng python3: `MO_PHONG_KHONG_PYPY=1`. Đo trên máy này (WSL, 1 ca, bộ đệm tuyến có sẵn): python3 khoảng 116 s, PyPy khoảng 85 s cả lượt kèm Excel.
- Ubuntu: chạy `bash modules/tong_hop/run-tong_hop.sh`, hoặc `python3 run_tong_hop.py [--days N] [--set module.khoa=gia_tri]`.
- Dựng lại Excel không chạy lại mô phỏng: `python3 run_tong_hop.py --report-only [--out thư_mục]`.
- **3D toàn nhà máy:** chạy `31-Tong-Hop-Xem-3D.cmd` (Ubuntu: `bash modules/tong_hop/run-tong_hop.sh view`). Bước 1: `build_tong_hop_world.py` dựng `tong_hop.sdf` từ `warehouse.sdf`, giữ nguyên tên và tọa độ model. Cảnh đủ cả nhà máy có 6.157 model. Gazebo tốn khoảng 6,5 MB RAM cho mỗi model (server 3 MB + cửa sổ 3,5 MB), dù là mesh hay khối hộp, nên cảnh đủ cần trên 40 GB. 3.680 model trong đó là thùng và hộp thuốc của khu 4 tầng. Cảnh 3D dựng cả 4 tầng với mọi trạm, công nhân, AGV, rack, xe đẩy và kệ Kho 04, nhưng chỉ vẽ một phần thùng / hộp thuốc của mỗi nhóm (`view_ty_le_hang_moi_tang` = 0.08: 1 trên 8 hộp của 1 rack, 2 trên 20 thùng của 1 xe đẩy picking, 19 trên 240 thùng khu bóc thùng sau xuất kho của 1 tầng) và 30% thùng của dock và băng tải sorting (`view_ty_le_thung_dock_sorting`). Mỗi công nhân là 1 model thay vì 4 (`view_gop_cong_nhan`). Cảnh còn khoảng 1.830 model, cần khoảng 12 GB. Mức cũ (0.15, vẽ hết thùng dock / sorting: khoảng 3.000 model, 20 GB) làm máy 32 GB đứng hình vì Windows chỉ còn khoảng 8 GB. Thùng / hộp không được vẽ vẫn được mô phỏng và tính vào báo cáo. `view_floor` = 1..4 trở lại cảnh cũ: dựng đủ 1 tầng (thùng dock / sorting vẫn theo `view_ty_le_thung_dock_sorting`). Bước 2: Gazebo mở cảnh, `run_tong_hop.py --view` chạy cùng mô hình như bản chạy nhanh, tua x10, vẫn tính đủ 4 tầng, nhưng chỉ gửi tư thế cho model có trong cảnh. Đóng cửa sổ Gazebo để dừng. Báo cáo phần đã chạy nằm ở `reports/tong_hop/xem-3d/`.
- Xem 3D riêng từng khu: file 22, 26, 27, 28. Các cảnh này dùng cùng tọa độ với cảnh tổng.

## Luồng trolley thành phẩm (chỉ ở xem 3D, File 31)

- Mỗi bàn P1 có một trolley thành phẩm. Đủ `finished_trolley_capacity` thùng thì một trong 4 AGV của 4 thang (Thang 01–04, CAD 5.2 1) mang trolley rỗng tới bàn, đổi lấy trolley đầy, xuống tầng 1, chạy theo làn Dock tới điểm thả AGV, lùi ra; công nhân đẩy trolley vào ô tập kết của Dock.
- AGV trên các tầng dùng chung bảng giữ chỗ theo khung thời gian với AGV U1/U2/P1 của tầng. Ở tầng 1, 4 AGV dùng một mạng làn riêng (lối ra thang, làn Dock, nhánh vào từng điểm thả) cũng giữ chỗ theo khung thời gian. Xe nâng nhập kho chỉ giữ chỗ chỗ giao cắt với làn Dock trong lúc chạy ngang qua.
- Luồng không chặn đóng gói P1 (bàn có sẵn trolley thành phẩm dự phòng) và AGV của luồng không vào thống kê AGV của báo cáo. Kết quả báo cáo của lượt xem 3D vẫn lệch nhẹ so với File 29 vì AGV và xe nâng phải nhường nhau và vì thứ tự sự kiện thay đổi.
- Giả định: trolley rỗng luôn có sẵn tại thang khi AGV quay về; xe tải nhận toàn bộ trolley đã tập kết vào cuối mỗi ca; tốc độ thang 0,8 m/s. Chọn Dock: Dock ít trolley nhất, nếu bằng nhau thì Dock gần thang nhất.
- Giả định trạng thái ổn định đầu ca (08/12/2026): trolley thành phẩm của các bàn đã có sẵn số thùng lệch nhau đều từ 0 đến 63 (`FinishedOutbound.initial_count`, xen kẽ tầng). Khi các bàn đóng gói cùng nhịp, trolley đầy lần lượt cách đều, không dồn cả 40 trolley vào cùng một lúc.

## Bố trí bàn đóng gói P1 (08/12/2026, theo hình người dùng gửi)

- Thứ tự: rack / AGV | công nhân | bàn đóng gói. Trolley thùng rỗng ở đầu bàn phía công nhân, trolley thành phẩm ở đầu bàn bên kia. Cả hai trolley đặt ngang (cạnh 1,2 m vuông góc với bàn), lùi về phía sau bàn: tâm cách mép bàn phía rack 1,2 m; cách đầu bàn 0,85 m (thùng rỗng) và 0,45 m (thành phẩm). Nguồn tọa độ duy nhất: `four_floor_scene._p1_trolley_xy_yaw`; `loose_goods.p1_trolley_pose`, `p1_aside_carton_pose`, `p1_finished_walk`, `finished_outbound` đều đọc từ đây.
- Lý do lùi ra sau: các trạm trong một hàng đặt sát nhau, trolley thẳng hàng với bàn sẽ đè lên chỗ công nhân hoặc trạm bên cạnh. Bố trí cũ (trolley thùng rỗng tại vạch CAD, trolley thành phẩm đối xứng qua bàn) đè lên rack / AGV và trolley của trạm kế bên.
- Công nhân đi vòng sau bàn tới trolley thành phẩm (`p1_finished_walk`); quãng đường này được tính vào thời gian đi bộ trong 17,3 s xử lý thùng.
- Hai trolley không làm công nhân phải chờ (`p1_trolley_never_blocks`, mặc định true): hết thùng rỗng thì nhặt tiếp bằng thùng dự phòng, AGV đổi trolley phía sau; trolley thành phẩm đầy thì AGV thang mang đi, bàn có trolley dự phòng.
- Xem 3D: công nhân U1, U2, P1 lặp động tác lấy → đặt trong toàn bộ thời gian xử lý các lọ không có model, không đứng yên. Thời gian kết thúc không đổi so với chạy nhanh.
- Lối AGV đổi trolley vẫn đi thẳng từ vị trí trolley ra hành lang (`p1_k06_route`), cắt qua khu rack của trạm. Trước đây cũng vậy; chưa có lối riêng trong CAD.

## Cập nhật 08/12/2026 (8 mục người dùng)

- **Bảng thông tin**: bảng theo khu (`bang_nang_suat`) chỉ hiện lưu lượng từng khu, không hiện vận tốc.
- **Khu pick hàng chẵn / pick hàng đặc biệt / phòng lạnh**: đẩy nguyên trolley nhiều thùng ra (`manual_sorting.py`), không tính vào báo cáo sản lượng. Đầu ca đã có sẵn vài trolley ở ba khu này.
- **Khu xếp pallet nhập kho (CAD 5.2 1)**: 2 × 4 ô 1,0 × 1,2 m, nguồn tọa độ `cad521_outbound.json` khối `floor1` (đọc qua `cad52_station_points`). Ô 0–3 hàng ngoài, 4–7 hàng trong. Tổ dock đặt vào ô trong khi ô ngoài cùng cột trống, sau đó ô ngoài. Xe nâng lấy ô ngoài trực tiếp; lấy ô trong khi ô ngoài cùng cột và hai ô ngoài cột bên cạnh trống (thân xe 1,3 m so với bước ô 1,05 m), các ô đó đóng với tổ dock tới khi xe rút ra. Không có thao tác đẩy pallet. Khi pallet của lệnh chưa lấy được, xe nâng lấy pallet chẵn khác đang chờ (pallet chẵn thay thế được nhau). Ô pallet lẻ dời −1,3 m theo x (giả định).
- **Xe nâng nhập kho**: còn pallet chờ ở buffer thì đi lấy luôn, không về chỗ chờ.
- **Buffer sau xuất kho**: mỗi trạm unpack 3 vị trí pallet cạnh trạm U2 (x −5,9, bước 1,15 m — giả định). AGV mang pallet từ băng xuất ra vị trí buffer, người unpack lên rack; pallet xuất tạm do AGV forklift thu về nhập lại kho.
- **AGV thành phẩm tránh vật cản**: tầng 1 đi làn phía tây theo CAD (y −4,24, nối vào lối dock ở x 2,37) thay vì chạy qua khu xếp pallet và ô pallet lẻ. Tầng 2–4: tuyến vào thang và vào trolley thành phẩm tìm bằng A* trên lưới vật cản của world (`tools/finished_agv_paths.py` → `finished_agv_paths.json`, ghép vào mạng AGV chung). **Chạy lại công cụ sau mỗi lần đổi world hoặc số bàn P1.** Mạng AGV CAD có sẵn vẫn sát vật cản ở đầu tuyến cạnh dãy bàn P1 (y 45,3) và hàng cột vàng (x −46).
- **Rack tầng 2–4**: chưa đối chiếu được — DXF 5.2 1 không chứa mảng rack, cần PDF xuất từ bản 5.2 1 hoặc DXF đã explode.
- **Chờ shuttle của tầng (sửa 08/12/2026)**: lệnh xuất chờ shuttle của chính tầng tối đa 3 s **mô phỏng** trước khi gọi shuttle dự phòng qua thang chuyển tầng (`controller._cond_wait_sim`). Trước đây là 3 s đồng hồ thật (File 29 ≈ vài trăm giây mô phỏng, đổi theo tải máy), nên kết quả mỗi lần chạy khác nhau; nay cùng cấu hình và `PYTHONHASHSEED` cho cùng kết quả. Kết quả trước ngày này không so trực tiếp được.
- **Tốc độ File 29**: tuyến AGV đã tìm được lưu ở `duoc-long-chau-mo-phong-module/.cache/agv_routes_<chữ ký>.pkl` và dùng lại ở lần chạy sau (chữ ký đổi khi mạng đường, thuật toán hoặc nền tảng đổi, nên không dùng nhầm tuyến; xóa thư mục `.cache` an toàn). Các tối ưu khác giữ nguyên từng sự kiện của mô phỏng.
- **Dừng mô phỏng (sửa 08/12/2026)**: tác vụ bị hủy lúc dừng được dọn trong tối đa 200 vòng lặp sự kiện thay vì 0,05 s đồng hồ thật, nên số việc ghi nhận cuối ca không còn phụ thuộc tốc độ máy.
- **Giây cuối ca**: các việc đang dở đúng lúc dừng (28.800 s × số ca) có thể được ghi nhận hoặc không tùy thứ tự tác vụ khi dừng, thứ tự này còn phụ thuộc nền tảng / thư mục chạy. Chênh lệch tối đa đã thấy: 1 chuyến AGV, 1 thùng P1 trong 1 ca (23 / 46.000 số liệu). Toàn bộ phần mô phỏng trước thời điểm dừng lặp lại y hệt.
- **Bảng lưu lượng File 31 (09/12/2026)**: bỏ các bảng số trong cảnh 3D (`view_bang_thong_so` = false, cảnh bớt 252 model). Thay bằng trang web ngoài Gazebo `bang_dieu_khien.py` + `bang_dieu_khien.html`: `run_tong_hop.py --view` mở máy chủ web trong tiến trình mô phỏng (`http://localhost:8765`, cổng `view_bang_dieu_khien_cong`), `run-tong_hop.sh view` tự mở trình duyệt Windows. Nội dung: đồng hồ ca, thẻ từng khu (dock, nhập kho, xuất kho, sorting, unpack sau sorting, unpack sau xuất kho, picking): đã làm / kế hoạch ca, lưu lượng mỗi giờ, đánh giá tiến độ từ giờ thứ 2; bảng theo tầng; biểu đồ lũy kế % kế hoạch theo phút. Cách đếm như bảng cũ (`bang_nang_suat.Counts`), kế hoạch như báo cáo (`bang_san_luong`), lượt rack picking theo `view_picking`. Tắt: `view_bang_dieu_khien` = false.
