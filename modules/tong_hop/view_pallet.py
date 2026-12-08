"""Hiện pallet xuất / nhập kho trong cảnh File 31 dù pallet đó không có model riêng.

Cảnh 3D chỉ dựng một phần pallet tồn kho (pallet_out_*, ví dụ 240 / 3.000) và không có model cho pallet tạo trong ca
(pallet_x_*), nên bộ lọc của File 31 (view_common.install_flush_filter) bỏ vị trí của chúng: pallet xuất kho tự động
không hiện. Lớp này đứng trước bộ lọc: khi một pallet như vậy rời ô kệ, nó mượn một model pallet_hien_<k> (dựng sẵn,
ẩn dưới đất: build_tong_hop_world.display_pallets) và model đi theo pallet; khi pallet về lại một ô kệ hoặc bị ẩn,
model được trả lại. Chỉ đổi phần hiển thị, không đổi mô phỏng.
"""
import re

PREFIX = 'pallet_hien_'
HIDE = (0., 0., -60., 0.)


def install(K):
    inner = K._flush_tx
    levels = [float(z) for z in K.C['storage_levels']]
    cells = {(round(x, 3), round(y, 3)) for x, y in (K.LAYOUT.slot_point(sid) for sid in K.LAYOUT.slots)}
    state = {'free': None, 'map': {}, 'warned': False}

    def in_rack(v):
        return (min(abs(v[2] - z) for z in levels) < 1e-3 and (round(v[0], 3), round(v[1], 3)) in cells)

    def flush(batch):
        if state['free'] is None:
            if not K.ENTITY_IDS:
                K._load_entity_ids()
            pool = [n for n in K.ENTITY_IDS if n.startswith(PREFIX)]
            state['free'] = sorted(pool, key=lambda n: int(re.sub(r'\D', '', n) or 0))
        out = {}
        for n, v in batch.items():
            if not n.startswith(('pallet_out_', 'pallet_x_')) or n in K.ENTITY_IDS or len(v) < 3:
                out[n] = v
                continue
            hidden = v[2] < -1.
            alias = state['map'].get(n)
            if alias is None:
                if hidden or in_rack(v):
                    continue                       # stays in its cell / not shown: nothing to draw
                if not state['free']:
                    if not state['warned']:
                        print(f'view_pallet: hết model {PREFIX}* (tăng view_so_pallet_hien_thi)', flush=True)
                        state['warned'] = True
                    continue
                alias = state['map'][n] = state['free'].pop(0)
            if hidden or in_rack(v):              # back in a rack cell or hidden: give the model back
                out[alias] = HIDE
                del state['map'][n]
                state['free'].append(alias)
            else:
                out[alias] = tuple(v[:4]) if len(v) >= 4 else (*v[:3], 0.)
        return inner(out)

    K._flush_tx = flush
    return state
