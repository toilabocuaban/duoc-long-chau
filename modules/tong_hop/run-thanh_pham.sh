#!/bin/bash
# Xem 3D riêng quy trình xuất thành phẩm (xem_thanh_pham.py): trạm picking -> thang -> tầng 1 -> điểm thả AGV ở dock.
#   bash run-thanh_pham.sh
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"
export TZ="${TZ:-Asia/Ho_Chi_Minh}"
source ../../graphics.sh
export GZ_SIM_RESOURCE_PATH="$(readlink -f ../..):${GZ_SIM_RESOURCE_PATH:-}"
export GZ_PARTITION=module_thanh_pham
python3 xem_thanh_pham.py build
gz sim -r --render-engine ogre thanh_pham.sdf > thanh_pham-gazebo.log 2>&1 &
sim_pid=$!
trap 'kill "$sim_pid" 2>/dev/null || true; pkill -f "gz sim.*thanh_pham.sdf" 2>/dev/null || true' EXIT
python3 ../../wait_gui.py > /dev/null
bash ../wait_scene_loaded.sh 800000 900
python3 -u xem_thanh_pham.py run &
ctl_pid=$!
# Closing the Gazebo window ends the demo.
while kill -0 "$sim_pid" 2>/dev/null && kill -0 "$ctl_pid" 2>/dev/null; do sleep 1; done
kill -TERM "$ctl_pid" 2>/dev/null || true
wait "$ctl_pid" 2>/dev/null || true
