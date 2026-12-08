#!/bin/bash
# Quay video 1 khu (1 góc nhìn), không mở cửa sổ Gazebo.   bash run-quay_khu.sh <khu> <thu_muc> [--thu]
# Khu và góc máy: khu_quay.json. Ghép mp4 trên Windows: python quay_khu.py ghep <thu_muc> <file.mp4>
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"
khu="$1"; out="$(readlink -m "$2")"; shift 2
mkdir -p "$out"
export TZ="${TZ:-Asia/Ho_Chi_Minh}"
export PYTHONHASHSEED=0          # cùng thứ tự như lần chạy thử chọn thời điểm (tools/quay/do_tham.py)
source ../../graphics.sh
export GZ_SIM_RESOURCE_PATH="$(readlink -f ../..):${GZ_SIM_RESOURCE_PATH:-}"
export GZ_PARTITION=module_quay_khu
if pgrep -af "gz sim" > /dev/null; then echo "Đang có Gazebo khác chạy (không đủ RAM cho 2 cảnh): hãy đóng trước."; exit 3; fi
python3 quay_khu.py build
gz sim -s -r --render-engine ogre quay.sdf > "$out/gazebo.log" 2>&1 &
sim=$!
mine() {
    for p in $(pgrep -f "gz sim" || true); do
        if tr '\0' '\n' < "/proc/$p/environ" 2>/dev/null | grep -q '^GZ_PARTITION=module_quay_khu'; then echo "$p"; fi
    done
}
stop_all() {
    kill "$sim" 2>/dev/null || true
    for p in $(mine); do kill "$p" 2>/dev/null || true; done
    for i in $(seq 1 15); do [[ -z "$(mine)" ]] && break; sleep 1; done
    for p in $(mine); do kill -9 "$p" 2>/dev/null || true; done      # the server may ignore SIGTERM while rendering
    rm -f quay.sdf
}
trap stop_all EXIT
for i in $(seq 1 300); do gz service -l 2>/dev/null | grep -q '^/world/warehouse/scene/info' && break; sleep 2; done
sleep 20
timeout 5400 python3 -u quay_khu.py run "$khu" "$out" "$@" > "$out/dieu_khien.log" 2>&1 || true
grep -E "khung|bắt đầu|bám|XONG|Error" "$out/dieu_khien.log" | tail -20
