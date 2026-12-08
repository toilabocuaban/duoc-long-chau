#!/bin/bash
# Mô phỏng tổng: the 4 modules together in the full factory model (controller.py).
#   bash run-tong_hop.sh          fast run (no 3D) of the configured days + Excel report in reports/tong_hop/
#   bash run-tong_hop.sh view     3D view of the whole factory (Gazebo), then the report of the viewed part in reports/tong_hop/xem-3d/
# The 3D scene (build_tong_hop_world.py) is warehouse.sdf with all 4 floors of the building and a share of their
# carton / medicine-box models (view_floor, view_ty_le_hang_moi_tang in tong_hop_config.json), so it fits the 24 GB of WSL.
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"
export TZ="${TZ:-Asia/Ho_Chi_Minh}"   # report time stamps in local time (WSL runs on UTC)
if [[ "${1:-fast}" == "fast" ]]; then
    # PyPy (JIT, cài bằng: bash cai_pypy.sh) chạy cùng mô hình nhanh hơn ~1,4 lần; chưa cài thì dùng python3.
    # Kết quả như python3 (sai khác chỉ ở chữ số cuối của các giá trị trung bình, do cách cộng số thực).
    PY=python3
    if [[ -x "$HOME/pypy/bin/pypy3" && "${MO_PHONG_KHONG_PYPY:-0}" != "1" ]]; then
        PY="$HOME/pypy/bin/pypy3"
    fi
    echo "Trình chạy: $("$PY" -c 'import sys,platform;print(platform.python_implementation(),sys.version.split()[0])')"
    "$PY" -u run_tong_hop.py
    exit 0
fi
source ../../graphics.sh
export GZ_SIM_RESOURCE_PATH="$(readlink -f ../..):${GZ_SIM_RESOURCE_PATH:-}"
export GZ_PARTITION=module_tong_hop      # own partition: the world is named "warehouse" like the full model
python3 build_tong_hop_world.py
gz sim -r --render-engine ogre tong_hop.sdf > tong_hop-gazebo.log 2>&1 &
sim_pid=$!
trap 'kill "$sim_pid" 2>/dev/null || true; pkill -f "gz sim.*tong_hop.sdf" 2>/dev/null || true' EXIT
python3 ../../wait_gui.py > /dev/null
bash ../wait_scene_loaded.sh 2000000 1200
python3 -u run_tong_hop.py --view &
ctl_pid=$!
# Flow dashboard outside Gazebo (bang_dieu_khien.py): open it in the Windows browser once it answers.
(
    port="$(python3 -c "import json;c=json.load(open('tong_hop_config.json',encoding='utf-8'));print(c.get('view_bang_dieu_khien_cong',8765) if c.get('view_bang_dieu_khien',True) else '')")"
    [[ -z "$port" ]] && exit 0
    for i in $(seq 1 600); do
        kill -0 "$ctl_pid" 2>/dev/null || exit 0
        for p in $(seq "$port" $((port + 9))); do
            if python3 -c "import urllib.request,sys;urllib.request.urlopen('http://localhost:$p/du_lieu',timeout=1)" 2>/dev/null; then
                echo "Bảng điều khiển lưu lượng: http://localhost:$p"
                powershell.exe -NoProfile -Command "Start-Process 'http://localhost:$p'" > /dev/null 2>&1 || true
                exit 0
            fi
        done
        sleep 1
    done
) &
# Closing the Gazebo window ends the run; the report of the simulated part is still written.
while kill -0 "$sim_pid" 2>/dev/null && kill -0 "$ctl_pid" 2>/dev/null; do sleep 1; done
if ! kill -0 "$sim_pid" 2>/dev/null && kill -0 "$ctl_pid" 2>/dev/null; then
    echo 'Đã đóng cửa sổ Gazebo: dừng mô phỏng và ghi báo cáo phần đã chạy...'
    kill -TERM "$ctl_pid" 2>/dev/null || true
fi
wait "$ctl_pid" 2>/dev/null || true
