#!/bin/bash
# Mô phỏng tổng: the 4 modules together in the full factory model (fast, no 3D) + Excel report in reports/tong_hop/.
#   bash run-tong_hop.sh
# 3D of the integrated model = the full model (run.sh); its full scene needs more memory than a 16 GB machine has.
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"
export TZ="${TZ:-Asia/Ho_Chi_Minh}"
if [[ "${1:-fast}" != "fast" ]]; then
    echo "Mô phỏng tổng chạy nhanh (không 3D). Xem 3D từng module bằng các file 22, 26, 27, 28." >&2
fi
python3 -u run_tong_hop.py
