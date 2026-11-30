"""Tên các khu khu 4 tầng hiển thị trong báo cáo Excel, config và tài liệu (người đọc là lãnh đạo).

Mã trong code và trong file kết quả JSON giữ nguyên (U1, Zone 05 / Z05, U2, P1) để không ảnh hưởng mô phỏng;
chỉ chữ hiển thị đổi theo bảng dưới. Kết quả của bản chạy cũ (tên cũ) được đổi tên khi dựng báo cáo (doi_ten).

  Mã cũ            Tên hiển thị
  U1               Khu bóc thùng sau sorting
  Zone 05 + U2     Khu bóc thùng sau xuất kho tự động (gộp 1 khu, công nhân gộp chung):
                     - việc kéo pallet + hạ thùng (trước là Zone 05)
                     - việc lấy lọ vào tote       (trước là U2)
  P1               Khu picking + đóng gói thành phẩm
"""
import re

KHU_U1 = 'Khu bóc thùng sau sorting'
KHU_U2 = 'Khu bóc thùng sau xuất kho tự động'
KHU_P1 = 'Khu picking + đóng gói thành phẩm'

# Ngắn gọn, dùng trong cột bảng / tiêu đề biểu đồ
U1 = 'Bóc thùng sau sorting'
U2 = 'Bóc thùng sau xuất kho'
P1 = 'Picking + đóng gói'
VIEC_KEO = 'kéo pallet + hạ thùng'       # trước là Zone 05
VIEC_LO = 'lấy lọ vào tote'              # trước là U2
Z05 = f'{U2} ({VIEC_KEO})'
U2_LO = f'{U2} ({VIEC_LO})'

CN_U1 = f'Công nhân {U1.lower()}'
CN_U2 = f'Công nhân {U2.lower()}'
CN_Z05 = f'{CN_U2} — {VIEC_KEO}'
CN_U2_LO = f'{CN_U2} — {VIEC_LO}'
CN_P1 = f'Công nhân {P1.lower()}'
AGV_U1 = f'AGV {U1.lower()}'
AGV_U2 = f'AGV {U2.lower()}'
AGV_P1 = f'AGV {P1.lower()}'

# Nhãn của nhóm công nhân / AGV theo mã nhóm trong kết quả
CONG_NHAN = {'U1': CN_U1, 'Z05': CN_Z05, 'U2': CN_U2_LO, 'P1': CN_P1}
AGV = {'U1': AGV_U1, 'U2': AGV_U2, 'P1': AGV_P1}
KHU = {'U1': KHU_U1, 'Z05': KHU_U2, 'U2': KHU_U2, 'P1': KHU_P1}

# Nhãn chỉ tiêu / nguồn lực do runner ghi vào kết quả JSON (bản cũ -> tên mới)
NHAN = {
    'U1: thùng bóc vào tote': f'{U1}: thùng bóc vào tote',
    'Zone 05: pallet kéo khỏi cổng': f'{U2}: pallet kéo khỏi cổng',
    'U2: thùng bóc vào tote': f'{U2}: thùng bóc vào tote',
    'P1: thùng đóng gói': f'{P1}: thùng đóng gói',
    'Công nhân U1': CN_U1, 'Công nhân Zone 05': CN_Z05, 'Công nhân U2': CN_U2_LO, 'Công nhân P1': CN_P1,
    'AGV U1': AGV_U1, 'AGV U2': AGV_U2, 'AGV P1': AGV_P1,
}

# Mã công nhân / AGV: U1-T1-N1 -> BSS-T1-N1 ...
_MA = [(re.compile(r'^U1-'), 'BSS-'), (re.compile(r'^Z05-'), 'BXK-KEO-'), (re.compile(r'^U2-'), 'BXK-LO-'), (re.compile(r'^P1-'), 'PDG-'),
       (re.compile(r'^u1_agv_'), 'agv_bss_'), (re.compile(r'^u2_agv_'), 'agv_bxk_'), (re.compile(r'^p1_agv_'), 'agv_pdg_')]
MA_GHI_CHU = ('Mã: BSS = bóc thùng sau sorting, BXK-KEO / BXK-LO = bóc thùng sau xuất kho (kéo pallet + hạ thùng / lấy lọ vào tote), '
              'PDG = picking + đóng gói; T = tầng, N = nhánh, S = trạm, CN = công nhân.')


def doi_ten(text):
    """Old label of a result file -> displayed name (unknown text unchanged)."""
    return NHAN.get(text, text) if isinstance(text, str) else text


def doi_ma(code):
    """Worker / AGV id of a result file (U1-T1-N1, u2_agv_1_0) -> displayed id."""
    if not isinstance(code, str):
        return code
    for rx, new in _MA:
        if rx.match(code):
            return rx.sub(new, code)
    return code


_CHU = [(re.compile(r'\bZone 05\b|\bZ05\b'), f'{U2.lower()} ({VIEC_KEO})'), (re.compile(r'\bU1\b'), U1.lower()),
        (re.compile(r'\bU2\b'), U2.lower()), (re.compile(r'\bP1\b'), P1.lower())]


def doi_chu(text):
    """Mid-sentence text of a result file (AGV route descriptions ...): old area codes -> displayed names, lower case."""
    if not isinstance(text, str):
        return text
    text = NHAN.get(text, text)
    for rx, new in _CHU:
        text = rx.sub(new, text)
    return text


def nhom_agv(code):
    """AGV group code of a result (U1 / U2 / P1) -> displayed name."""
    return AGV.get(code, code)
