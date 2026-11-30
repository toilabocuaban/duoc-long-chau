# Module 2 — Kho tự động: quy định và quy tắc mô phỏng

Module này **không viết lại** logic kho. Nó nạp [controller.py](../../controller.py) của mô hình toàn nhà máy như một
thư viện và chạy nguyên các hàm xe nâng, thang nâng, shuttle, hoàn kho, sạc pin. Mọi tọa độ, tuyến đường, khoá liên
động đều là của mô hình tổng. Module chỉ thay **hai đầu bàn giao** với Module 1 và Module 4 (mục 7). Các con số mặc
định lấy từ [kho_config.json](kho_config.json).

## 1. Phạm vi và ranh giới

| | Nội dung |
|---|---|
| **Bắt đầu (nhập)** | Pallet nằm trong ô buffer nhập kho (8 ô), do Module 1 giao |
| **Bắt đầu (xuất)** | Lệnh xuất được đặt |
| **Bắt đầu (hoàn)** | Khu bóc thùng sau xuất kho bắt đầu đưa pallet dư về cổng tầng |
| **Kết thúc (nhập, hoàn)** | Pallet đã được shuttle đặt vào ô kệ |
| **Kết thúc (xuất)** | Pallet ra cổng xuất ở tầng 1 – 4 và được khu bóc thùng sau xuất kho kéo đi |
| **Không gồm** | Công việc của khu bóc thùng sau xuất kho tự động (hạ thùng, kéo/đẩy pallet bằng xe nâng tay) — thuộc Module 4 |

## 2. Thông số đầu vào

| Nhóm | Thông số (khoá) | Mặc định |
|---|---|---|
| Thời gian | Số ca `days`, thời gian ca `cycle_duration_s` | 10 ca × 8 giờ |
| Nhập | Pallet đến buffer / ca `inbound_pallets_per_shift` | 280 (= 150 chẵn + 130 lẻ >10 từ Module 1) |
| Xuất | Pallet bóc hết / ca `outbound_full_per_shift` | 300 |
| Xuất | Tỉ lệ xuất tạm `partial_every` | 1/5 lệnh → 375 lệnh/ca (300 bóc hết + 75 xuất tạm) |
| Xuất tạm | Thùng khu bóc thùng sau xuất kho hạ ra / thùng trên pallet | 20 / 30 → 10 thùng hoàn kho |
| Tồn kho | Tồn đầu kỳ `initial_stock_pallets` | 3.000 pallet |
| Khâu sau | Khu bóc thùng sau xuất kho kéo pallet khỏi cổng `gate_clear_s` | 40 s |
| Khâu sau | Khu bóc thùng sau xuất kho hạ thùng pallet xuất tạm `partial_return_after_s` | 600 s |
| Khâu sau | Kéo pallet hoàn ra chỗ chờ / đẩy vào cổng | 30 / 30 s |
| Thiết bị | Vận tốc xe nâng / shuttle / thang | 1,8 / 1,0 / 0,6 m/s |
| Thiết bị | Shuttle định vị / đổi hướng / nâng mâm | 5 / 5 / 2,5 s |
| Thiết bị | Thang dừng ổn định | 2 s |
| Pin | Shuttle chạy liên tục / sạc | 7 / 2 giờ |
| Tính toán | Bước thời gian `step_dt` | 0,1 s |

Số lượng thiết bị theo CAD, không đổi bằng thông số: 2 xe nâng, 8 ô buffer, 2 thang nhập, 2 thang xuất (mỗi thang
xuất phục vụ 4 tầng xuất), 10 shuttle (9 xe chính, mỗi tầng kệ 1 xe, cộng 1 xe dự phòng), 9 tầng kệ.

## 3. Đầu vào đều

1. Pallet nhập đến cách nhau `thời gian ca / 280` ≈ 103 s. Nếu cả 8 ô đều có pallet, pallet phải chờ tại dock theo
   thứ tự đến (Docking bị chặn). Thời gian chờ này được báo cáo riêng.
2. Lệnh xuất đặt cách nhau `thời gian ca / 375` ≈ 77 s. Lệnh thứ 3, 8, 13… (1/5) là xuất tạm.
4. Mỗi ngày giống nhau. Mỗi đầu ca shuttle và xe nâng đã sạc đầy (quy tắc sạc đêm của mô hình tổng).

## 4. Nhập kho (xe nâng → thang nhập → shuttle)

1. Xe nâng nhận pallet theo thứ tự vào ô (hàng đợi chung, 2 xe).
2. Xe xin lối đi khu dock (khoá chung với công nhân Docking khi ghép module), rồi xin **khoá thao tác ô buffer**:
   mỗi lúc chỉ 1 xe được ra/vào khu ô buffer.
3. Xe chạy tới ô, nâng pallet, lùi và quay ra lối chở hàng, chạy về cổng nhập. Ô buffer được trả lại ngay khi xe đã ra
   khỏi khu ô.
4. Chọn cổng nhập: ưu tiên cổng đang rảnh và không có xe chờ, xen kẽ theo số thứ tự pallet.
5. Tại cổng, xe xin **khoá cổng nhập** (gồm băng xích, thang và bàn đệm tầng). Thang phải hạ xuống sàn và đứng ổn
   định 2 s thì xe mới đặt pallet lên băng xích. Sau đó xe về bãi đỗ theo lối về.
   - Khi về tới cột đỗ trên lối về mà có pallet đang chờ và pin không cần sạc, xe chạy tiếp đi lấy pallet mà không
     vào bãi đỗ (xe 1, hoặc khi xe kia đang sạc).
6. Bàn xoay đầu băng xích xoay pallet 90° trong 4 s (giả định, CAD chưa ghi), để pallet vào kho với chiều X = 1,2 m.
7. Pallet lên thang. Thang nâng tới tầng kệ, đứng ổn định, chuyển pallet sang bàn đệm tầng.
   - **Tầng kệ:** luân phiên tầng 1 → 9 theo số thứ tự pallet.
   - **Ô kệ:** theo danh sách ô cất của layout (`LAYOUT.job_slots`), xoay vòng.
8. Shuttle của tầng được gọi với **ưu tiên cao** ngay khi xe nâng tới cổng, để chạy sẵn về gần thang. Shuttle nâng
   mâm lấy pallet khỏi bàn đệm, chở tới ô, hạ mâm, rồi ra lối đi gần nhất.
9. Bàn đệm tầng hoạt động độc lập với thang: cổng nhập được trả lại ngay khi pallet đã nằm trên bàn đệm. Thang chỉ phải
   chờ khi bàn đệm của tầng đích đã đủ `inbound_buffer_slots` pallet (mặc định 1). Đặt `inbound_lift_waits_pickup`
   = true để quay lại cách cũ (giữ cổng tới khi shuttle lấy pallet).

## 5. Xuất kho (shuttle → thang xuất → cổng tầng)

1. Hai bộ điều phối xuất (mỗi thang xuất một bộ) lấy lệnh từ hàng đợi chung. Mỗi bộ xử lý tối đa 8 lệnh cùng lúc.
2. Chọn tầng xuất: xoay vòng tầng 1 → 4, ưu tiên tầng có cổng đang rảnh.
3. Lệnh lấy pallet **cũ nhất** trong kho (vào trước ra trước, tồn đầu kỳ trước).
4. Xin khoá bàn đệm xuất của tầng kệ, rồi xin shuttle của tầng. Shuttle chạy tới ô, nâng mâm, chở tới bàn đệm xuất,
   hạ mâm.
5. Xin **khoá thang xuất**. Thang lên tầng kệ, ổn định 2 s, nhận pallet (lúc này bàn đệm được trả lại), xuống tầng
   xuất, ổn định 2 s.
6. Xin khoá góc chuyển, đưa pallet ra góc. Thang được trả lại. Xin khoá cổng, đưa pallet ra cổng.
7. Pallet nằm ở cổng tới khi khu bóc thùng sau xuất kho kéo đi (`gate_clear_s`). Cổng bận trong thời gian đó.
8. **Xuất tạm:** lệnh xuất tạm chỉ áp dụng cho pallet còn đủ thùng. Nếu pallet lấy ra đã là pallet dư (ít thùng), nó
   được bóc hết và lượt xuất tạm dồn sang pallet đầy kế tiếp.

## 6. Hoàn kho (cổng tầng → thang xuất → shuttle)

1. Pallet hoàn chỉ có pallet xuất tạm:
   - Pallet xuất tạm còn 10 thùng, quay lại sau `partial_return_after_s`.
2. **Giai đoạn 1** (không giữ khoá nào của kho): khu bóc thùng sau xuất kho kéo pallet ra chỗ chờ cạnh cổng (`return_stage_s`).
3. Pallet chờ tại đây khi thang xuất đó đang có lệnh **xuất bóc hết**, tối đa 120 s. Hàng xuất được ưu tiên hơn hàng
   hoàn.
4. **Giai đoạn 2:** xin khoá theo thứ tự cố định để không bị khoá chéo: bàn đệm tầng kệ → thang xuất → góc → cổng.
   Khu bóc thùng sau xuất kho đẩy pallet vào cổng (`return_push_s`). Pallet qua góc, thang hạ xuống tầng xuất, nhận pallet, nâng lên tầng
   kệ, chuyển sang bàn đệm.
5. Shuttle của tầng lấy pallet và cất vào ô:
   - Pallet xuất tạm về đúng ô cũ.

   Pallet hoàn trở thành tồn kho và có thể được xuất lại sau.

## 7. Điểm bàn giao (thay cho module khác khi chạy riêng)

| Hàm của mô hình tổng | Khi chạy riêng Module 2 | Khi gộp |
|---|---|---|
| `arrivals` (Docking giao pallet) | Pallet vào ô đều theo `inbound_pallets_per_shift` | Module 1 |
| `requests` (lệnh xuất theo chỗ trống khu bóc thùng sau xuất kho) | Lệnh đều theo kế hoạch | Module 4 |
| `_claim_z05_spot` / `_release_z05_spot` | Không giới hạn chỗ bóc; chọn tầng xoay vòng | Module 4 |
| `_z05_pull_from_gate` | Chờ `gate_clear_s` rồi giải phóng cổng | Module 4 |
| `z05_unpack_pallet` | Bóc hết: pallet rời hệ thống. Xuất tạm: chờ `partial_return_after_s` rồi gọi hàm hoàn kho thật | Module 4 |
| `_z05_jack_transfer`, `_run_busy_worker`, `_z05_return_jack_home` | Chờ `return_stage_s` / `return_push_s` | Module 4 |

Mọi hàm còn lại chạy nguyên bản: `agv_worker`, `_run_inbound_job`, `outbound_worker`, `_z05_return_partial_pallet`,
`acquire_shuttle_lease`, `shuttle_async`, sạc pin, chọn cổng, khoá liên động.

## 8. Pin và sạc

- **Shuttle:** chạy liên tục 7 giờ thì đi sạc 2 giờ (hoặc khi pin ≤ 20%). Khi đó shuttle dự phòng được đưa tới tầng
  bằng thang chuyển shuttle để thay. Đầu mỗi ca mọi shuttle đầy pin.
- **Xe nâng người lái:** theo quy tắc sạc của mô hình tổng (chạy 6 – 8 giờ, sạc 2 – 3 giờ). Đầu mỗi ca đầy pin.

## 9. Định nghĩa chỉ tiêu

| Chỉ tiêu | Cách tính |
|---|---|
| Kỳ đánh giá | `days × cycle_duration_s`. Chỉ đếm việc xong trong kỳ; mô phỏng dừng đúng cuối kỳ |
| Tần suất vào / ra | Kế hoạch / giờ ca; sản lượng xong trong kỳ / giờ kỳ |
| Chu trình nhập | Pallet vào ô buffer → shuttle đặt vào kệ |
| Chu trình xuất | Đặt lệnh → pallet ra cổng tầng |
| Chu trình hoàn | Khu bóc thùng sau xuất kho bắt đầu đưa về → shuttle đặt vào kệ |
| Làm việc / Chờ / Rảnh | Theo bộ ghi của mô hình tổng (`report_exporter.SimulationTracker`): làm việc = đang chuyển động hoặc thao tác; chờ = có lệnh nhưng đợi thiết bị khác; rảnh = phần còn lại. Ba phần cộng lại 100%. Riêng thang tách thêm **Bị chặn** (đứng nhưng chưa nhận được việc khác: đang giữ pallet chờ ô góc, hoặc pallet còn trên bàn đệm nhập); Chờ của thang chỉ gồm đợi xe nâng đặt pallet và pallet đã ở bàn đệm xuất mà thang chưa tới. Không tính thời gian chờ Z05, chờ shuttle lấy hàng, xe nâng chờ cổng. Bốn phần cộng lại 100% |
| Tồn cuối ca | Pallet nhập chưa cất xong / lệnh chưa ra cổng lúc hết ca |

## 10. Tiêu chí ĐẠT / KHÔNG ĐẠT

1. **Nhập, xuất trong kỳ** ≥ kế hoạch cả kỳ, trừ phần bắt đầu sát cuối kỳ. Phần trừ = (chu trình nhanh nhất / nhịp
   đến), làm tròn lên, cộng 1. Cột Đáp ứng luôn so với kế hoạch đầy đủ, không vượt 100%.
2. **Hoàn kho** ≥ số pallet hoàn đã được đưa về trong kỳ, trừ số pallet bắt đầu trong khoảng một chu trình hoàn P95
   trước cuối kỳ. Pallet hoàn đến không đều (theo lệnh xuất tạm) và chu trình dài, nên dùng P95 thay cho chu trình
   nhanh nhất.
3. **Pallet nhập tồn cuối ca** và **lệnh xuất tồn cuối ca** không tăng dần: TB nửa sau của các ngày ổn định (bỏ ngày
   1) không vượt TB nửa đầu quá 1.
4. Thời gian Docking phải chờ ô buffer chỉ dùng để tham khảo.

## 11. Giả định và giới hạn

- Bàn xoay đầu băng xích nhập mất 4 s (giả định có sẵn trong mô hình tổng).
- Khâu sau không giới hạn số chỗ bóc. Thời gian của khu bóc thùng sau xuất kho là giả định (`gate_clear_s`, `partial_return_after_s`,
  `return_*_s`), cần thay bằng kết quả Module 4 khi có.
- Ô cất hàng chọn xoay vòng theo layout. Mô hình chưa tối ưu vị trí theo tần suất xuất (ABC).
- Không mô phỏng sự cố ngẫu nhiên, bảo trì, kiểm kê.

## 12. Nguồn tọa độ

Không có tọa độ nào khai báo trong module. Ô buffer lấy từ `config.json` (`inbound_pickup_slots`). Cổng, thang, bàn
đệm, ô kệ, lối shuttle lấy từ `design_layout.json` qua `cad_navigation.LAYOUT`. Bãi đỗ và tuyến xe nâng lấy từ
`agv_motion.py`. Tầng kệ và tầng xuất lấy từ `config.json`.

## 13. Cách chạy

| Việc | Lệnh |
|---|---|
| Báo cáo (Windows) | Mở `23-Kho-Bao-Cao.cmd` (khoảng 20 phút cho 10 ca) → `reports/kho_tu_dong/Bao_Cao_Kho_Moi_Nhat.xlsx` |
| Trong Ubuntu | `bash run-kho_tu_dong.sh` |
| Đổi thông số nhanh | `python3 run_kho.py --set outbound_full_per_shift=350 --set days=3` |
| Kiểm thử | `python3 -m unittest test_kho -v` |
| Xem 3D (Windows) | Mở `27-Kho-Xem-3D.cmd` (Ubuntu: `bash run-kho_tu_dong.sh view`). Tua ×10, 1 ca (`view_days`). Đóng cửa sổ Gazebo để dừng; báo cáo phần đã chạy ở `reports/kho_tu_dong/xem-3d/` |

**Cảnh 3D (`kho_tu_dong.sdf`, khoảng 1.000 model):**

- Gồm kho 9 tầng (kệ, ray, shuttle, thang chuyển shuttle, trạm sạc), thang nhập/xuất với băng xích, bàn đệm từng tầng, cổng xuất 4 tầng, 2 xe nâng, pallet và thùng của pallet hoàn.
- Model được lấy nguyên từ `warehouse.sdf` (`build_kho_world.py`, `modules/view_common.py`).
- Chỉ dựng `view_stock_models` (450) pallet tồn đầu kỳ, tại đúng ô kệ của chúng. Đây là các pallet được xuất trước theo vào trước ra trước: 1 ca xuất 375 pallet. Phần tồn còn lại vẫn có trong mô phỏng nhưng không vẽ. Khối "illustrative_stock" của mô hình tổng (hàng minh họa tĩnh) không được đưa vào, để kệ hiện đúng hàng thật.
- Pallet hoàn từ khu bóc thùng sau xuất kho xuất hiện ở các tầng của nhà 4 tầng. Nhà 4 tầng thuộc Module 4 nên không có trong cảnh: pallet hoàn hiện lơ lửng ở cao độ tầng cho tới khi vào cổng.
- Mô phỏng chỉ bắt đầu sau khi Gazebo dựng xong cảnh (`modules/wait_scene_loaded.sh`).
