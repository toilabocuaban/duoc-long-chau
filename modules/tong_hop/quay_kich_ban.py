"""Kịch bản 3 video: góc máy từng cảnh, chú thích, số liệu hiện trên màn hình.

CANH[đoạn] = [(giây, chú thích, vị trí máy đầu, điểm nhìn đầu, vị trí máy cuối, điểm nhìn cuối)]
"""
F4 = 13.5           # floor 4 level

TIEU_DE = {'inbound': ('1. KHU VỰC INBOUND', 'Nhận hàng · Sorting hàng lẻ · Unpack sau sorting'),
           'luu_tru': ('2. KHU VỰC LƯU TRỮ', 'Kho tự động 4-Way Shuttle · Xuất kho · Unpack sau xuất kho'),
           'sorting_vc': ('KHU SORTING VÀ VẬN CHUYỂN AGV', 'Unpack sau sorting · Cấp rack, trolley ra trạm picking · Trả rack, trolley (tầng 4)'),
           'picking': ('3. KHU VỰC PICKING', '55 AGV mỗi tầng · 5 trạm dãy Bắc + 5 trạm dãy Tây (tầng 4)')}

# simulated second at which filming starts
BAT_DAU = {'sorting_vc': 1350, 'inbound': 1500, 'luu_tru': 1500, 'picking': 1500}

CANH = {
    'sorting_vc': [
        (12, 'Khu sorting: thùng theo băng tải tới trạm unpack box (tầng 4)', (-37, -2, F4 + 9.5), (-24, 11, F4 + 1), (-13, 1, F4 + 7.5), (-19, 12.5, F4 + 1)),
        (12, 'AGV chở rack / trolley từ trạm unpack sau sorting', 'theo', 'u1'),
        (15, '1. AGV lấy rack hộp thuốc từ khu lưu trữ ra trạm picking', 'theo', 'rack_ra'),
        (15, '2. AGV lấy trolley thùng carton trống ra trạm picking', 'theo', 'trolley_ra'),
        (15, '3. AGV trả rack từ trạm picking về khu lưu trữ', 'theo', 'rack_ve'),
        (15, '4. AGV trả trolley từ trạm picking về khu tập kết', 'theo', 'trolley_ve'),
    ],
    'inbound': [
        (13, 'Dock nhận hàng: năng suất tổng và từng cửa', (-8, -42, 17), (-22, -9, 4.5), (-40, -34, 12), (-32, -9, 4)),
        (12, 'Khu bốc thùng hàng lẻ lên băng tải', (-2, -18, 8), (-9, -1, 2.8), (-14, -15, 6.5), (-10, -1, 2.8)),
        (11, 'Băng tải xoắn đưa thùng lên 4 tầng', (-52, -30, 26), (-16, 4, 8), (-36, -36, 30), (-16, 4, 9)),
        (13, 'Tầng 4: năng suất từng trạm unpack sau sorting', (-37, 0, F4 + 8), (-27, 13, F4 + 2.4), (-9, 0, F4 + 7), (-17, 13, F4 + 2.4)),
        (11, 'Tầng 4: toàn khu unpack và AGV đưa rack về khu lưu trữ', (-22, -9, F4 + 13), (-22, 15, F4 + 2), (-36, 1, F4 + 12), (-22, 20, F4 + 1)),
    ],
    'luu_tru': [
        (10, 'Buffer nhập kho: xe nâng đưa pallet vào băng tải', (6, -24, 9), (15, -3, 2.5), (22, -21, 8), (17, -3, 2.5)),
        (10, 'Thang nâng nhập đưa pallet lên tầng kệ', (47, -25, 11), (30, 1, 7), (31, -27, 15), (29, 1, 8)),
        (13, 'Hệ rack 9 tầng và 4-Way Shuttle: năng suất từng tầng kệ', (50, -34, 36), (27, 8, 19), (30, -27, 31), (27, 5, 22)),
        (10, 'Tầng 4: thang nâng xuất và cổng xuất', (-19, 25, F4 + 8), (0, 36, F4 + 3), (-15, 40, F4 + 7), (0, 35, F4 + 3)),
        (10, 'Tầng 4: AGV Forklift kéo pallet tới trạm unpack pallet', (-18, 25, F4 + 7), (-2, 33, F4 + 2), (-15, 42, F4 + 6), (-2, 32, F4 + 2)),
        (11, 'Tầng 4: năng suất từng trạm unpack box sau xuất kho', (-23, 17, F4 + 9), (-7, 24, F4 + 2.5), (-21, 40, F4 + 8), (-7, 35, F4 + 2.5)),
    ],
    'picking': [
        (11, 'Toàn cảnh khu picking: 55 AGV, 10 trạm', (-6, 8, F4 + 24), (-36, 38, F4), (-16, 14, F4 + 21), (-36, 38, F4)),
        (11, 'AGV chui gầm, nâng rack thuốc từ khu lưu trữ', (-17, 15, F4 + 9), (-29, 28, F4 + .5), (-24, 18, F4 + 7), (-34, 32, F4 + .5)),
        (12, 'Dãy Bắc: năng suất từng trạm, rack tới trạm và chờ cạnh trạm', (-20, 36, F4 + 6.5), (-26, 48.7, F4 + 2.2), (-43, 36, F4 + 6.5), (-37, 48.7, F4 + 2.2)),
        (9, 'Công nhân nhặt hàng tại trạm (goods-to-person)', (-30, 42, F4 + 4.6), (-33, 48, F4 + 1.8), (-36, 42, F4 + 4.4), (-34, 48, F4 + 1.8)),
        (12, 'Dãy Tây: năng suất từng trạm', (-37, 26, F4 + 7), (-48.9, 30, F4 + 2.2), (-37, 45, F4 + 7), (-48.9, 41, F4 + 2.2)),
        (8, 'Sản lượng tổng tầng và các khâu', (-30, 28, F4 + 9), (-31, 49, F4 + 4.5), (-27, 12, F4 + 17), (-28, 49, F4 + 5)),
    ],
}

# panel of live figures (cumulative since the start of the shift): (label, key of so_lieu.json, plan of one shift)
SO_LIEU = {
    'sorting_vc': [('Thùng unpack sau sorting', 'u1_4', 900), ('Lượt rack ra trạm picking', 'p_rack', 3000),
                   ('Lượt đổi trolley tại trạm', 'doi_trolley', None), ('Thùng đóng gói tại picking', 'p_thung', 4000)],
    'inbound': [('Xe tải dỡ xong', 'xe', 60), ('Pallet lẻ bốc lên băng', 'le', 120), ('Thùng lẻ tới 4 tầng', 'thungle', 3600),
                ('Thùng unpack sau sorting', 'u1', 3600)],
    'luu_tru': [('Pallet tới buffer nhập', 'buffer', 280), ('Pallet nhập lên kệ', 'nhap', 280), ('Pallet ra cổng tầng', 'xuat', 400),
                ('Pallet kéo khỏi cổng', 'keo', 400), ('Pallet hoàn kho', 'hoan', 133), ('Thùng unpack sau xuất kho', 'u2', 9340)],
    'picking': [('Thùng đóng gói (tầng 4)', 'p_thung', 4000), ('Hộp thuốc đã soạn (tầng 4)', 'p_hop', 200000),
                ('Lượt rack ra trạm (tầng 4)', 'p_rack', 3000)],
}
