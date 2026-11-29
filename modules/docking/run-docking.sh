#!/bin/bash
# Module 1 - Docking.
#   bash run-docking.sh            fast run (no 3D) of the configured days + Excel report in reports/docking/
#   bash run-docking.sh view       3D view of the dock area only (Gazebo), then the report of the viewed period
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"
export TZ="${TZ:-Asia/Ho_Chi_Minh}"   # report time stamps in local time (WSL runs on UTC)
mode="${1:-fast}"
if [[ "$mode" == "fast" ]]; then
    python3 run_docking.py
    exit 0
fi
source ../../graphics.sh
export GZ_PARTITION=module_docking
python3 build_docking_world.py
gz sim -r --render-engine ogre docking.sdf > docking-gazebo.log 2>&1 &
sim_pid=$!
trap 'kill "$sim_pid" 2>/dev/null || true; pkill -f "gz sim.*docking.sdf" 2>/dev/null || true' EXIT
python3 run_docking.py --view --days "${DOCKING_VIEW_DAYS:-1}" &
ctl_pid=$!
# Closing the Gazebo window ends the run; the report of the simulated period is still written.
while kill -0 "$sim_pid" 2>/dev/null && kill -0 "$ctl_pid" 2>/dev/null; do sleep 1; done
wait "$ctl_pid" 2>/dev/null || true
