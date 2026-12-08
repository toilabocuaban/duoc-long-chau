#!/bin/bash
# Chỉnh góc quay trong cửa sổ Gazebo của file 32 (cùng partition module_tong_hop).
cd "$(dirname "$(readlink -f "$0")")"
source ../../graphics.sh
export GZ_PARTITION=module_tong_hop
exec python3 -u quay_goc.py
