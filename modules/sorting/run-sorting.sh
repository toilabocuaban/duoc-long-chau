#!/bin/bash
# Module 3 - Sorting.
#   bash run-sorting.sh          capacity sweep (3 shifts per load) + fast run (no 3D) of the configured days + Excel report
#   bash run-sorting.sh view     3D view of the sorting area only (Gazebo), then the report of the viewed period
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"
export TZ="${TZ:-Asia/Ho_Chi_Minh}"   # report time stamps in local time (WSL runs on UTC)
if [[ "${1:-fast}" == "fast" ]]; then
    echo "Quét năng lực tối đa (tăng dần số pallet/ca):"
    python3 -u capacity_sorting.py
    python3 -u run_sorting.py
    exit 0
fi
source ../../graphics.sh
export GZ_SIM_RESOURCE_PATH="$(readlink -f ../..):${GZ_SIM_RESOURCE_PATH:-}"
export GZ_PARTITION=module_sorting       # own partition: the world is named "warehouse" like the full model
python3 build_sorting_world.py
gz sim -r --render-engine ogre sorting.sdf > sorting-gazebo.log 2>&1 &
sim_pid=$!
trap 'kill "$sim_pid" 2>/dev/null || true; pkill -f "gz sim.*sorting.sdf" 2>/dev/null || true' EXIT
python3 ../../wait_gui.py > /dev/null
bash ../wait_scene_loaded.sh 600000
python3 -u run_sorting.py --view &
ctl_pid=$!
# Closing the Gazebo window ends the run; the report of the simulated part is still written.
while kill -0 "$sim_pid" 2>/dev/null && kill -0 "$ctl_pid" 2>/dev/null; do sleep 1; done
if ! kill -0 "$sim_pid" 2>/dev/null && kill -0 "$ctl_pid" 2>/dev/null; then
    echo 'Đã đóng cửa sổ Gazebo: dừng mô phỏng và ghi báo cáo phần đã chạy...'
    kill -TERM "$ctl_pid" 2>/dev/null || true
fi
wait "$ctl_pid" 2>/dev/null || true
