# Module 3 — Sorting: quy định và quy tắc mô phỏng

Công nhân tầng 1 bốc thùng từ pallet lẻ (< 10 thùng/SKU) lên băng tải thùng. Băng tải, băng nghiêng và xoắn ốc đưa thùng lên 4 tầng, đến đầu 6 nhánh sorting của mỗi tầng.

## 1. Phạm vi và điểm bàn giao

| Điểm | Phía trước | Phía sau |
|---|---|---|
| Bắt đầu: pallet lẻ < 10 nằm trên vị trí cấp băng | Module 1 (Docking) đặt pallet vào vị trí | Module 3 |
| Kết thúc: thùng đến đầu nhánh sorting (`*U632`) của tầng đích | Module 3 | Module 4 (công nhân U1 bóc thùng) |
| Thùng gom hoàn kho (30%) | Module 3 đưa thùng lên tầng | Module 4 gom thành pallet tại Zone 05 → Module 2 cất lại kho |

- Pallet lẻ > 10 thùng/SKU **không** vào module này. Các pallet này đi buffer nhập kho tự động, theo quyết định ở Module 1.
- Module 3 không mô phỏng công nhân U1, AGV đổi rack hay trolley. Thùng rời module ngay khi đến đầu nhánh.

## 2. Dùng lại code mô hình tổng

Module nạp `controller.py` như thư viện và chạy nguyên các phần sau:

| Phần | Code gốc |
|---|---|
| Công nhân bốc thùng: đi sang pallet, cúi, bốc, quay lại, đặt lên băng `*U758` | `loose_worker`, `operator_cycle`, `_operator_cycle` |
| Hai công nhân dùng chung pallet; mỗi người ưu tiên pallet ở vị trí gần mình | `LoosePool`, `loose_spot_order_for_op` |
| Chọn tầng đích và nhánh | `loose_worker`: thùng thứ k lên tầng (k mod 4)+1; nhánh = k div 4, chia vòng 6 nhánh |
| Chọn thùng gom hoàn kho | `odd_carton_is_returned(floor, branch)`: rải đều 3/10 thùng của mỗi nhánh, tức 30% của mỗi tầng |
| Tuyến thùng: băng `*U758` → băng nghiêng → `*U752` → xoắn ốc → vòng sorting → nhánh `*U632` | `loose_goods.route`, `controller.follow_path` |
| Tọa độ vị trí pallet, công nhân, băng, xoắn ốc | `config.json` (`loose_pallet_spots`), `four_floor_layout.json`, CAD |

Module chỉ thay 2 chỗ:

1. **Nguồn pallet** (`SortingModule.pallet_arrivals`) thay cho Docking.
2. **`carton_trip`**: dùng nguyên tuyến và chuyển động băng của bản gốc, nhưng dừng ở đầu nhánh thay vì gọi U1. Thùng gom hoàn được đếm vào `ODD_RETURN_PENDING` của tầng, giống bản gốc.

Bài kiểm thử `test_route_ends_at_the_branch_head_of_the_full_model` xác nhận điểm cuối của tuyến trùng đầu nhánh `*U632` của mô hình tổng ở cả 4 tầng × 6 nhánh.

## 3. Đầu vào (`sorting_config.json`)

| Khoá | Mặc định | Ý nghĩa |
|---|---|---|
| `odd_pallets_per_shift` | 120 | Pallet lẻ < 10 / ca, đến đều (cách 240 giây) |
| `cartons_per_pallet` | null | null = số thùng theo kế hoạch xe tải của mô hình tổng (28–34 thùng, ≈ 3.560 thùng/ca) |
| `spot_count` | 8 | Vị trí cấp băng dùng, cùng thứ tự với Module 1 |
| `operator_count` | 2 | Công nhân bốc thùng (vị trí CAD) |
| `loose_unpack_s_range` | 3–5 s | Chu kỳ bốc 1 thùng |
| `worker_walk_speed_range_mps` | 0,6–0,8 | Vận tốc đi bộ |
| `carton_conveyor_speed` | 2,0 m/s | Vận tốc băng thùng (xem mục 6) |
| `carton_belt_pitch_m` | 0,6 m | Khoảng cách tối thiểu giữa 2 thùng, dùng để tính năng lực băng |
| `odd_return_ratio` | 0,3 | Tỉ lệ thùng gom hoàn kho |
| `odd_return_cartons_per_pallet` | 30 | Thùng / pallet hoàn |

Đổi thông số khi chạy: `python3 run_sorting.py --set operator_count=1 --set odd_pallets_per_shift=200`.

## 4. Quy tắc vận hành

1. Pallet đến vào vị trí trống đầu tiên theo thứ tự ưu tiên của mô hình tổng (vị trí nằm trong phạm vi băng `*U758` trước). Nếu cả 8 vị trí đều có pallet, pallet chờ ở Docking. Thời gian chờ này được báo cáo.
2. Vị trí chỉ được giải phóng khi thùng cuối cùng của pallet đã lên băng.
3. Mỗi lần bốc, công nhân lấy 1 thùng trên cùng của pallet. Công nhân ưu tiên pallet ở vị trí của mình, rồi sang giúp pallet khác.
4. Chu kỳ 1 thùng = thời gian đi sang vị trí băng mới (nếu đổi chỗ) + đi ra pallet + thao tác + đi về. Tổng tối thiểu bằng chu kỳ bốc 3–5 giây.
5. Băng tải không mô phỏng xếp hàng hay va chạm giữa các thùng, giống mô hình tổng.

## 5. Tiêu chí đánh giá

Chỉ đếm việc xong trong kỳ (10 ca). Cột "Đáp ứng" luôn so với kế hoạch đầy đủ.

| Tiêu chí | ĐẠT khi |
|---|---|
| Pallet bốc hết | ≥ kế hoạch − (số pallet đến trong thời gian chu trình pallet nhanh nhất cuối kỳ + 1) |
| Thùng đến đầu nhánh | ≥ thùng kế hoạch − (thùng của các pallet trên + 1 pallet lớn nhất + thùng còn trên băng trong thời gian vận chuyển dài nhất) |
| Pallet tồn cuối ca | Không tăng dần: TB nửa sau các ngày ổn định ≤ TB nửa đầu + 1 (bỏ ngày 1) |
| Docking chờ vị trí | THAM KHẢO |
| Khoảng cách thùng tại điểm nhập băng nghiêng | THAM KHẢO: số cặp thùng cách < `carton_belt_pitch_m` |

Phần trừ hao tính theo chu trình **nhanh nhất**. Chu trình dài nhất sẽ dài ra khi quá tải và che mất tình trạng không đạt.

**Quét năng lực** (`capacity_sorting.py`): chạy lại module ở 1×, 1,5×, 2×… kế hoạch, mỗi mức 3 ca, dừng sau 2 mức không đạt. Mức cao nhất còn đạt là năng lực tối đa với nhân lực hiện tại.

## 6. Điểm cần biết trong code mô hình tổng (chưa sửa ở file gốc)

- **Vận tốc băng thùng:** `follow_path` gọi `engine.move(kind='conveyor')`, nên vận tốc bị giới hạn theo `conveyor_speed` của băng pallet (0,6 m/s) và tính trên khoảng cách thẳng giữa 2 đầu tuyến. Vì vậy vận tốc hiệu dụng ≈ 1,76 m/s, không phải 2,0. Báo cáo ghi cả hai giá trị.
- **Thùng hoàn (đã sửa trong `controller.py`, 2026-11-29):** quy tắc là 30% lượng thùng lên **mỗi tầng**. Trước đây code đếm 3/10 trên một dãy chung cho mọi thùng. Dãy này trùng nhịp với chia vòng 4 tầng và 6 nhánh, nên tầng 2 và tầng 4 nhận gấp đôi thùng hoàn so với tầng 1 và tầng 3. Nay `odd_carton_is_returned(floor, branch)` đếm riêng theo từng tầng và nhánh: mỗi nhánh, và vì thế mỗi tầng, hoàn đúng 30%.
- **Không chặn khoảng cách thùng:** khoảng 8,5% cặp thùng cách nhau < 0,6 m tại điểm nhập băng nghiêng, do hai công nhân đặt thùng gần cùng lúc.
- **"Hỗ trợ chéo" của OP-T1-01 gần 100%:** pallet luôn vào vị trí ưu tiên đầu tiên, là vị trí chính của OP-T1-02. Thường chỉ có 1 pallet trên vị trí, nên OP-T1-01 luôn bốc ở pallet "không phải của mình". Chu kỳ của hai người gần như nhau.

## 7. Cách chạy

- Windows: chạy `24-Sorting-Bao-Cao.cmd`, khoảng 1 phút (gồm quét năng lực và 10 ca).
- WSL: chạy `bash modules/sorting/run-sorting.sh`, hoặc chỉ `python3 run_sorting.py [--days N]`.
- Dựng lại Excel không chạy lại mô phỏng: `python3 run_sorting.py --report-only`.
- Kiểm thử: `python3 -m unittest test_sorting -v`.
- Kết quả: `reports/sorting/` gồm `Bao_Cao_Sorting_Moi_Nhat.xlsx`, `ket_qua_sorting.json`, `ket_qua_sorting_day_du.json` và `nang_luc_sorting.json`.
- Xem 3D: chạy `28-Sorting-Xem-3D.cmd` (hoặc `bash run-sorting.sh view`).
  - Cảnh `sorting.sdf` có khoảng 510 model: vỏ nhà 4 tầng (băng tải, băng nghiêng, xoắn ốc, vòng sorting và nhánh của cả 4 tầng), 8 vị trí pallet lẻ, 2 công nhân và các thùng.
  - Model được lấy nguyên từ `warehouse.sdf` (`build_sorting_world.py`, `modules/view_common.py`). Tua ×5, chạy 1 ca (`view_days`).
  - Mô phỏng chỉ bắt đầu sau khi Gazebo dựng xong cảnh. Đóng cửa sổ để dừng; báo cáo của phần đã chạy được ghi vào `reports/sorting/xem-3d/`.
  - Các trạm U1 ở đầu nhánh thuộc Module 4 nên không có trong cảnh này: thùng biến mất khi đến đầu nhánh.
