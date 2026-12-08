#!/bin/bash
# Quay khung hình 1 công đoạn, không mở cửa sổ Gazebo.   bash run-quay_video.sh inbound|luu_tru|picking <thu_muc> [--thu]
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"
doan="$1"; out="$(readlink -m "$2")"; shift 2
mkdir -p "$out"; rm -f "$out/so_lieu.json" "$out/vitri.json"
export TZ="${TZ:-Asia/Ho_Chi_Minh}"
source ../../graphics.sh
export GZ_SIM_RESOURCE_PATH="$(readlink -f ../..):${GZ_SIM_RESOURCE_PATH:-}"
export GZ_PARTITION=module_quay_video
if pgrep -af "gz sim"; then echo "Đang có Gazebo khác chạy (không đủ RAM cho 2 cảnh): hãy đóng trước."; exit 3; fi
python3 quay_video.py build "$doan"
gz sim -s -r --render-engine ogre quay.sdf > "$out/gazebo.log" 2>&1 &
sim=$!
ctl=""
stop_all() {
    [[ -n "$ctl" ]] && kill -9 "$ctl" 2>/dev/null || true
    kill "$sim" 2>/dev/null || true
    for p in $(pgrep -f "gz sim" || true); do
        if tr '\0' '\n' < "/proc/$p/environ" 2>/dev/null | grep -q '^GZ_PARTITION=module_quay_video'; then kill "$p" 2>/dev/null || true; fi
    done
    rm -f quay.sdf
}
trap stop_all EXIT
for i in $(seq 1 300); do gz service -l 2>/dev/null | grep -q '^/world/warehouse/scene/info' && break; sleep 2; done
sleep 20
if [[ "$doan" == sorting_vc || "$doan" == picking ]]; then       # frame-by-frame: the controller films by itself
    rm -f "$out/khung.json"
    timeout 3000 python3 -u quay_video.py run "$doan" "$out" > "$out/dieu_khien.log" 2>&1 || true
    grep -E "khung|cảnh|XONG|Error" "$out/dieu_khien.log" | tail -30
    [[ -f "$out/khung.json" ]]; exit
fi
python3 -u quay_video.py run "$doan" "$out" > "$out/dieu_khien.log" 2>&1 &
ctl=$!
python3 -u quay_phim.py "$doan" "$out" "$@"
free -m | head -2
