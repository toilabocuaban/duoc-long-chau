"""Chạy thử luồng File 31 (run_tong_hop.py --view) không Gazebo để chọn góc và thời điểm quay video từng khu.

    python3 do_tham.py ROOT OUT SIM_SECONDS

Ghi OUT/hinh_hoc.json (tọa độ dock, ô pallet lẻ, ô buffer nhập, cổng kho, trạm U1/U2/P1, thang thành phẩm...),
OUT/su_kien.jsonl (mọi sự kiện, có demo_time_s) và OUT/vi_tri.jsonl (mỗi 2 s mô phỏng: vị trí xe nâng, AGV, công nhân).
Mô phỏng tất định (PYTHONHASHSEED=0, cùng cấu hình), nên lần quay thật lặp lại đúng các thời điểm này.
"""
import asyncio
import inspect
import json
import os
import sys
from pathlib import Path

ROOT = Path(sys.argv[1]).resolve()
OUT = Path(sys.argv[2]).resolve()
SIM = float(sys.argv[3])
OUT.mkdir(parents=True, exist_ok=True)
sys.path[:0] = [str(ROOT / 'modules' / 'tong_hop'), str(ROOT / 'modules'), str(ROOT)]
os.chdir(ROOT)
import run_tong_hop as R

src = inspect.getsource(R.load_controller)
src = src.replace("sys.argv = ['controller.py', '--continuous', '--duration', dur]",
                  f"sys.argv = ['controller.py', '--no-gz', '--continuous', '--duration', str({SIM})]")
assert '--no-gz' in src
exec(src, R.__dict__)
lc = R.__dict__['load_controller']
HOLD = {}
PREFIX = ('agv_', 'fork_', 'finished_agv_', 'z05_agv', 'u1_agv_', 'u2_agv_', 'p1_agv_', 'op', 'truck_dock_', 'pallet_')


def geometry(K):
    LG, FF = K.LG, K.LG.FF
    g = {'docks': [{'id': d['id'], 'x': d['x'], 'rear_y': d['rear_y']} for d in K.dock_flow.docks],
         'loose_spots': [list(s) for s in K.LOOSE_SPOTS],
         'inbound_bays': [list(s) for s in K.INBOUND_PICKUP_SLOTS],
         'parks': [list(p) for p in K.PARKS],
         'ports_in': K.LAYOUT.data['ports']['in'], 'ports_out': K.LAYOUT.data['ports']['out'],
         'levels': list(LG.LEVELS), 'floors': list(LG.floors()),
         'spirals': {str(k): {kk: v for kk, v in sp.items() if isinstance(v, (int, float))} for k, sp in LG.SPIRAL_FROM.items()},
         'u1_stations': {str(f): [list(LG.u1_station(f, b)) for b in range(len(LG.BRANCHES))] for f in LG.floors()},
         'u2_spots': [list(s) for s in FF.unpack_station_spots()],
         'p1_stations': {str(f): [list(LG.p1_station(f, i)) for i in range(len(LG.P1_STATIONS))] for f in LG.floors()}}
    try:
        import finished_outbound as F
        g['finished_lifts'] = [list(p) for p in F.LIFTS]
        g['finished_docks'] = [{'id': d['id'], 'drop': list(F.drop_xy(d)) if hasattr(F, 'drop_xy') else None} for d in F.DOCKS]
    except Exception as exc:          # informative only
        g['finished_error'] = str(exc)
    return g


def load_controller(*a, **k):
    K = lc(*a, **k)
    HOLD['K'] = K
    K._flush_tx = lambda batch: None
    (OUT / 'hinh_hoc.json').write_text(json.dumps(geometry(K), ensure_ascii=False, default=str, indent=1), encoding='utf-8')
    main0 = K.main

    async def main():
        f = open(OUT / 'vi_tri.jsonl', 'w', encoding='utf-8')

        async def sampler():
            while not K.STOP_REQUESTED:
                pos = {n: [round(v, 3) for v in p[:4]] for n, p in list(K.poses.items())
                       if n.startswith(PREFIX) and len(p) >= 3 and p[2] > -1}
                f.write(json.dumps({'t': round(K.scheduler.time, 2), 'p': pos}) + '\n')
                await K.engine.until(K.scheduler.time + 2.)
        task = asyncio.ensure_future(sampler()) if os.environ.get('THAM_VITRI', '1') == '1' else None
        try:
            await main0()
        finally:
            if task: task.cancel()
            f.close()
    K.main = main
    return K


R.load_controller = load_controller
cfg_read = R.read_json


def read_json(p):
    d = cfg_read(p)
    if Path(p).name == 'tong_hop_config.json':
        d = dict(d)
        d['view_speed_multiplier'] = float(os.environ.get('THAM_TUA', 500))
    return d


R.read_json = read_json
sys.argv = ['run_tong_hop.py', '--view', '--days', '1', '--out', str(OUT / 'bao_cao')]
try:
    R.main()
finally:
    K = HOLD.get('K')
    if K is not None:
        with open(OUT / 'su_kien.jsonl', 'w', encoding='utf-8') as f:
            for e in K.events:
                f.write(json.dumps(e, ensure_ascii=False, default=str) + '\n')
        extra = {'p1_visits': getattr(K, 'P1_VISIT_RECORDS', []),
                 'finished': getattr(getattr(K, 'FINISHED_OUTBOUND', None), 'stats', None)}
        (OUT / 'them.json').write_text(json.dumps(extra, ensure_ascii=False, default=str), encoding='utf-8')
        print('SU_KIEN', len(K.events), 'mô phỏng', K.scheduler.time, flush=True)
