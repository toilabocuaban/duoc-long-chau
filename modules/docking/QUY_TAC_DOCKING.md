# Module 1 — Docking: quy định và quy tắc mô phỏng

Tài liệu này ghi lại mọi quy tắc mà module Docking đang dùng khi chạy. Các con số mặc định lấy từ
[docking_config.json](docking_config.json). Phần quy trình tại cửa dock dùng chung code với mô hình toàn nhà máy
([dock_flow.py](../../dock_flow.py), [truck_plan.py](../../truck_plan.py)).

## 1. Phạm vi và ranh giới

| | Nội dung |
|---|---|
| **Bắt đầu** | Xe tải đến cổng nhà máy |
| **Kết thúc** | Pallet được đặt vào ô đích và hạ xuống sàn |
| **Đầu ra 1** | Pallet chẵn và pallet lẻ >10 thùng/SKU tại **buffer nhập kho tự động** (8 ô), bàn giao cho Module 2 — Kho tự động |
| **Đầu ra 2** | Pallet lẻ <10 thùng/SKU tại **vị trí cấp băng tải sorting** (8 vị trí), bàn giao cho Module 3 — Sorting |
| **Không gồm** | Xe nâng chở pallet chẵn vào kho, công nhân bốc thùng lẻ lên băng tải, mọi khâu phía sau |

Khâu sau được thay bằng một **thời gian giữ pallet** cố định tại mỗi loại ô (mục 6).

## 2. Thông số đầu vào

| Nhóm | Thông số (khoá trong `docking_config.json`) | Mặc định |
|---|---|---|
| Thời gian | Số ca `days` / thời gian 1 ca `cycle_duration_s` | 10 ca / 28.800 s (8 giờ) |
| Xe tải | Số xe/ca `inbound_trucks_per_day` | 60 |
| Xe tải | Khoảng cách 2 xe `inbound_truck_interval_s` | `null` = 8 giờ / 60 xe = 480 s |
| Xe tải | Thùng/xe `inbound_cartons_per_truck` | 200 |
| Pallet | Chẵn/ca `warehouse_inbound_target` | 150 |
| Pallet | Lẻ >10 thùng/SKU, lẻ <10 thùng/SKU | 130, 120 |
| Pallet | Đích của lẻ >10 `odd_gt10_destination` | `"kho"` (hoặc `"sorting"`) |
| Cửa dock | Số cửa `dock_active_count`, thứ tự `dock_active_ids` | 11, [4, 5, 9, 10, 1, 2, 3, 6, 7, 8, 11] |
| Công nhân | Số người dùng chung `dock_worker_pool` | 7 |
| Công nhân | Tối đa trên 1 xe `dock_workers_per_truck` | 2 (1 chính + 1 hỗ trợ) |
| Thao tác | Dỡ + xếp 1 thùng `dock_carton_s_range` | 5 – 10 s |
| Thao tác | Đặt pallet trống / scan pallet / scan SKU / quấn màng | 20 / 10 / 20 / 30 s |
| Di chuyển | Đi bộ `worker_walk_speed_range_mps` / kéo pallet `dock_pallet_speed` | 0,6 – 0,8 / 1,0 m/s |
| Buffer | Số ô chẵn `even_buffer_count` / lẻ `odd_buffer_count` | 8 / 8 (tối đa 8, vị trí theo CAD) |
| Khâu sau | Thời gian giữ pallet `even_buffer_hold_s` / `odd_buffer_hold_s` | 0 / 0 s |
| Ngẫu nhiên | `seed` | 20261128 |

## 3. Đối tượng

| Đối tượng | Số lượng | Vai trò |
|---|---|---|
| Xe tải | 60/ca | Chở 200 thùng rời (không có pallet), cả hàng chẵn và lẻ |
| Cửa dock | 11 | Mỗi cửa nhận 1 xe một lúc |
| Công nhân dock | 7 | Nhóm chung, không gắn cố định với cửa nào |
| Xe nâng tay | 2/cửa | Xe 1 kéo pallet đi buffer; xe 2 ở lại để xếp pallet kế tiếp |
| Chồng pallet trống | 1/cửa | Nguồn pallet trống, không giới hạn số lượng |
| Ô buffer chẵn | 8 | Mỗi ô chứa 1 pallet |
| Vị trí pallet lẻ | 8 | Mỗi vị trí chứa 1 pallet |

## 4. Kế hoạch xe tải (đầu vào đều)

1. Xe đến **đều**: xe thứ k của ngày d đến lúc `d × thời gian ca + k × khoảng cách`. Xe đầu ca đến lúc 0:00, xe cuối
   đến lúc 7:52 (với 60 xe, 480 s).
2. Mỗi ngày có 400 pallet chia cho 60 xe: 40 xe có 7 pallet, 20 xe có 6 pallet. Pallet chẵn (150) và các loại pallet
   lẻ được rải đều trên các xe.
3. 200 thùng của một xe chia đều cho các pallet của xe, mỗi pallet 28 – 29 hoặc 33 – 34 thùng.
4. Loại của từng pallet (chẵn, lẻ >10, lẻ <10) đã biết từ lúc xe đến. Kế hoạch giống hệt nhau mọi ngày.
5. Đích theo loại:

   | Loại | Số pallet/ca | Đích | Thao tác tại dock |
   |---|---|---|---|
   | Chẵn | 150 | Buffer nhập kho tự động | Đủ bước của pallet đi kho |
   | Lẻ >10 thùng/SKU | 130 | Buffer nhập kho tự động (mặc định) | Đủ bước của pallet đi kho |
   | Lẻ <10 thùng/SKU | 120 | Vị trí cấp băng tải sorting | Bước của pallet đi sorting |

   Mỗi ca có 280 pallet vào buffer kho và 120 pallet ra cấp băng sorting. Đặt `odd_gt10_destination` = `"sorting"`
   để trả lẻ >10 về luồng sorting như bản trước.

## 5. Quy trình tại cửa dock

### 5.1 Nhận xe

1. Xe đến thì vào hàng chờ chung. Cửa nào rảnh trước thì nhận xe đứng đầu hàng.
2. Xe vào cửa rồi mới chờ công nhân. Cần 1 công nhân **chính** thì mới bắt đầu dỡ.
3. Công nhân được phân **theo thứ tự xe chờ trước**. Người vừa xong một xe không được giữ lại cho cửa của mình nếu
   đang có xe khác chờ người.

### 5.2 Xếp một pallet

"Pallet đi kho" gồm pallet chẵn và (mặc định) pallet lẻ >10 thùng/SKU. "Pallet đi sorting" là pallet lẻ <10.
Pallet lẻ đi kho cần scan, nhập SKU và quấn màng giống pallet chẵn để được nhận vào kho tự động (đã xác nhận 29/11/2026).

| Bước | Pallet đi kho | Pallet đi sorting |
|---|---|---|
| 1. Đặt pallet trống từ chồng pallet vào vị trí xếp | 20 s | 20 s |
| 2. Scan mã pallet | 10 s | — |
| 3. Dỡ từng thùng từ xe và xếp lên pallet | 5 – 10 s/thùng | 5 – 10 s/thùng |
| 4. Chờ có ô trống đúng loại (mục 6) | nếu cần | nếu cần |
| 5. Scan SKU và nhập số lượng | 20 s | — |
| 6. Quấn màng | 30 s | — |
| 7. Chờ được qua lối đi (mục 7) | nếu cần | nếu cần |
| 8. Kéo pallet bằng xe nâng tay tới ô, hạ xuống, rút xe nâng | theo quãng đường | theo quãng đường |
| 9. Quay về cửa bằng xe nâng tay rỗng | theo quãng đường | theo quãng đường |

- **Bước 3:** thời gian của mỗi thùng là ngẫu nhiên trong khoảng 5 – 10 s. Riêng khoảng mặc định, tổng thời gian xếp
  pallet được giới hạn trong **3 – 5 phút**, trong đó đặt pallet trống chiếm 20 s. Cách làm: mỗi pallet lấy một nhịp
  cơ bản ngẫu nhiên, mỗi thùng dao động quanh nhịp đó tối đa ±0,6 s. Thời gian mỗi thùng chia đôi: nửa dỡ khỏi xe,
  nửa xếp lên pallet.
- **Bước 7 – 9:** đường đi bám theo CAD. Pallet có tải đi lối trong y ≈ −5,35 m với vận tốc kéo pallet; xe nâng rỗng
  quay về theo lối y ≈ −4,15 m với vận tốc đi bộ.
- **Xe được giải phóng** ngay khi thùng cuối cùng rời xe (hết bước 3 của pallet cuối). Cửa vẫn bận cho đến khi
  pallet cuối được giao xong và công nhân về lại nhóm chung.

### 5.3 Công nhân hỗ trợ (người thứ 2)

1. Ở đầu mỗi pallet, nếu có người rảnh và **không có xe nào đang chờ người**, một người sẽ vào xe làm hỗ trợ.
2. Ở đầu mỗi pallet, nếu xe đang có người hỗ trợ mà có xe khác đang chờ người, người hỗ trợ rời đi ngay.
3. Hai người **không làm nhanh hơn** ở bước dỡ và xếp thùng, vì thời gian mỗi thùng giữ nguyên. Lợi ích là làm
   **gối đầu**: trong lúc người chính kéo pallet đi buffer, người hỗ trợ dùng xe nâng tay thứ 2 đặt pallet trống mới,
   scan (nếu chẵn) và tiếp tục dỡ thùng. Người chính quay về thì làm tiếp từ thùng mà người hỗ trợ đang dở.
4. Có người hỗ trợ thì bước 1 (đặt pallet trống) do 2 người cùng làm, nhưng vẫn tốn 20 s.

## 6. Quy tắc buffer (ranh giới với khâu sau)

1. Pallet chỉ vào ô **đúng đích** (mục 4): pallet đi kho vào buffer nhập kho, pallet đi sorting vào vị trí cấp băng.
   Không chuyển sang đích khác khi đích của mình đã đầy.
2. Chỉ xin ô sau khi pallet đã xếp xong (hết bước 3). Hết ô thì công nhân đứng chờ tại cửa với pallet đã xếp.
3. Thứ tự chọn ô:
   - **Ô chẵn:** ô trống có số nhỏ nhất (1 → 8).
   - **Vị trí lẻ:** ưu tiên các vị trí cạnh băng tải U758, sau đó vị trí gần x = −7,75 m nhất. Thứ tự này giống mô hình
     toàn nhà máy.
4. Pallet được giải phóng khỏi ô sau đúng `even_buffer_hold_s` hoặc `odd_buffer_hold_s` kể từ lúc đặt xuống.
   - Bằng 0 nghĩa là khâu sau lấy ngay, tức Docking được đánh giá với khâu sau **không giới hạn**.
   - Khi ghép module, thay bằng thời gian thực tế của Module 2 hoặc Module 3.

## 7. Lối đi chung

Một công nhân kéo pallet chiếm đoạn lối đi rộng ±1,5 m quanh cửa của mình. Tối đa 8 người kéo cùng lúc, với điều kiện
các đoạn lối đi không chồng lên nhau. Trong module này chưa có xe nâng của Module 2 chạy cắt qua lối đi.

## 8. Ngẫu nhiên và lặp lại

- **Thời gian thao tác:** thời gian xếp thùng (mục 5.2) và vận tốc đi bộ cho mỗi lần đi (0,6 – 0,8 m/s, phân bố đều)
  là ngẫu nhiên. Mọi thời gian thao tác khác cố định.
- **Lặp lại:** cùng `seed` và cùng thông số thì cùng kết quả. Đổi `seed` để xem mức dao động.

## 9. Định nghĩa chỉ tiêu trong báo cáo

| Chỉ tiêu | Cách tính |
|---|---|
| Kỳ đánh giá | `days × cycle_duration_s`. Chỉ đếm việc xong trong kỳ; xe còn dở sau kỳ được dỡ nốt và báo riêng |
| Tần suất vào / giờ | Kế hoạch 1 ca / số giờ của ca |
| Tần suất ra / giờ | Sản lượng xong trong kỳ / số giờ của kỳ |
| Nhịp ra | 3.600 / tần suất ra (giây giữa 2 đơn vị đầu ra) |
| Thời gian giải phóng xe | Xe đến → thùng cuối rời xe |
| Xe chờ cửa / chờ người | Xe đến → vào cửa / vào cửa → có người chính |
| Cửa bận cho 1 xe | Vào cửa → giao xong pallet cuối |
| Công nhân có việc % | Thời gian được giao cho xe (chính + hỗ trợ), trừ thời gian chờ, chia cho số người × thời gian kỳ |
| Công nhân vai trò chính % | Thời gian làm người chính / (số người × thời gian kỳ). Đây là phần việc tối thiểu bắt buộc |
| Công nhân chờ % | Thời gian có pallet xong nhưng chưa có ô (bước 4) hoặc chưa được qua lối đi (bước 7) |
| Cửa dock bận % | Thời gian cửa có xe và đang xử lý / (số cửa × thời gian kỳ) |
| Buffer TB / lớn nhất | Số ô có pallet, trung bình theo thời gian / lớn nhất |
| Xe tồn cuối ca | Xe đã đến nhưng chưa được giải phóng lúc hết ca |

## 10. Tiêu chí ĐẠT / KHÔNG ĐẠT

1. **Sản lượng trong kỳ.** Xe, thùng, pallet tới buffer kho và pallet tới cấp băng sorting xong trong kỳ phải ≥
   **ngưỡng đạt** = kế hoạch cả kỳ trừ phần của các xe đến sát cuối kỳ. Số xe được trừ = (thời gian giải phóng xe nhanh
   nhất / khoảng cách xe), làm tròn lên, cộng 1. Đây là các xe không thể xong trong kỳ dù năng lực có dư.
   Cột **Đáp ứng** luôn = thực tế / **kế hoạch đầy đủ**, nên không vượt 100%. Phần trừ chỉ dùng để chấm ĐẠT, không
   dùng làm mẫu số.
2. **Xe tồn cuối ca không tăng dần.** Trung bình nửa sau của các ngày ổn định không được vượt trung bình nửa đầu quá
   1 xe. Nếu tồn tăng dần, năng lực đang thấp hơn đầu vào.
3. **Thời điểm xong kế hoạch ngày** chỉ dùng để tham khảo, không chấm. Xe đến đều tới 7:52, nên kế hoạch ngày luôn
   xong sau 8 giờ.
4. Ngày 1 bắt đầu với dock trống, nên không dùng cho số liệu "TB / ngày".

## 11. Giả định và giới hạn

- Không mô phỏng: nghỉ giữa ca, sự cố thiết bị, xe đến sớm hoặc trễ, hàng hư, kiểm đếm sai, giới hạn bãi chờ xe ngoài
  cổng, số pallet trống còn trong chồng.
- Không có xe nâng hoặc AGV của các module khác trên lối đi chung.
- Công nhân không mệt và không đổi năng suất trong ca.
- 3D chỉ để quan sát. Kết quả báo cáo dùng chạy nhanh không 3D, với cùng quy tắc và cùng thời gian.

## 12. Khác biệt so với mô hình toàn nhà máy

| Điểm | Toàn nhà máy (`controller.py`) | Module Docking |
|---|---|---|
| Khoảng cách xe | 420 s (`config.json`), xe cuối đến lúc 6:53 | 480 s = 8 giờ / 60 xe (đầu vào đều theo thời gian vận hành) |
| Khâu sau | Xe nâng và công nhân sorting thật | Thời gian giữ pallet cố định (mặc định 0) |
| Phân công nhân | Người vừa rảnh có thể lấy luôn xe kế tiếp của cửa mình | Xe chờ người trước được phục vụ trước |
| Lối đi chung | Có xe nâng chạy cắt ngang | Chỉ công nhân dock |

Điểm phân công nhân chỉ khác khi thiếu người. Ví dụ với 4 công nhân, mô hình cũ để một xe chờ hơn 37 giờ, còn module
này giới hạn ở 77 phút. Cần sửa `dock_flow.py` nếu muốn mô hình toàn nhà máy dùng cùng quy tắc.

## 13. Nguồn tọa độ (để gộp module)

Module không tự đặt tọa độ nào cho thiết bị hay vị trí. Kiểm tra ngày 29/11/2026: 563 mô hình chung giữa `docking.sdf`
và `warehouse.sdf` lệch tọa độ bằng 0.

| Dữ liệu | Nguồn dùng chung |
|---|---|
| Cửa dock, vị trí xe tải | `dock_layout.json` (trích CAD) qua `truck_scene.py` |
| Ô buffer kho, vị trí cấp băng sorting | `config.json`: `inbound_pickup_slots`, `loose_pallet_spots` |
| Vị trí xếp pallet, chồng pallet, lối đi xe nâng tay | `dock_flow.py` |
| Mô hình 3D dock, công nhân, xe nâng tay | `dock_flow.scene()`, `truck_scene.add_scene()` (giống `build_world.py`) |

Riêng của module (bỏ đi khi gộp): nền sàn `docking_site` và mô hình pallet trên buffer `dk_even_buf_*`,
`dk_odd_buf_*`. Mô hình toàn nhà máy dùng `pallet_*` và `loose_pallet_*` cho vai trò này.

## 14. Cách chạy

| Việc | Lệnh |
|---|---|
| Báo cáo (Windows) | Mở `21-Docking-Bao-Cao.cmd` ở thư mục dự án → `reports/docking/Bao_Cao_Docking_Moi_Nhat.xlsx` |
| Xem 3D (Windows) | Mở `22-Docking-Xem-3D.cmd`: chỉ dựng khu dock, khoảng 580 mô hình |
| Trong Ubuntu | `bash run-docking.sh` hoặc `bash run-docking.sh view` |
| Đổi thông số nhanh | `python3 run_docking.py --set dock_worker_pool=6 --set days=5` |
| Kiểm thử | `python3 -m unittest test_docking -v` |
