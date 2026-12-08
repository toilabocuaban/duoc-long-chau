#!/bin/bash
# Xem 3D toàn nhà máy, phương án 55 AGV picking + 5 trạm Bắc + 5 trạm Tây, bảng năng suất theo khu (xem_3d_picking.py).
#   bash run-xem_55agv.sh view [--tang 0]
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"
export TZ="${TZ:-Asia/Ho_Chi_Minh}"   # report time stamps in local time (WSL runs on UTC)
mode="${1:-view}"; shift || true
if [[ "$mode" == "fast" ]]; then
    python3 -u xem_3d_picking.py fast
    exit 0
fi
source ../../graphics.sh
export GZ_SIM_RESOURCE_PATH="$(readlink -f ../..):${GZ_SIM_RESOURCE_PATH:-}"
export GZ_PARTITION=module_tong_hop      # own partition: the world is named "warehouse" like the full model
python3 xem_3d_picking.py build "$@"
gz sim -r --render-engine ogre tong_hop.sdf > tong_hop-gazebo.log 2>&1 &
sim_pid=$!
trap 'kill "$sim_pid" 2>/dev/null || true; pkill -f "gz sim.*tong_hop.sdf" 2>/dev/null || true' EXIT
python3 ../../wait_gui.py > /dev/null
bash ../wait_scene_loaded.sh 2000000 1200
python3 -u xem_3d_picking.py run &
ctl_pid=$!
# Closing the Gazebo window ends the run; the report of the simulated part is still written.
while kill -0 "$sim_pid" 2>/dev/null && kill -0 "$ctl_pid" 2>/dev/null; do sleep 1; done
if ! kill -0 "$sim_pid" 2>/dev/null && kill -0 "$ctl_pid" 2>/dev/null; then
    echo 'Đã đóng cửa sổ Gazebo: dừng mô phỏng và ghi báo cáo phần đã chạy...'
    kill -TERM "$ctl_pid" 2>/dev/null || true
fi
wait "$ctl_pid" 2>/dev/null || true
