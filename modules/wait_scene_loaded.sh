#!/bin/bash
# Wait until the Gazebo GUI has built the 3D scene before the simulation starts streaming poses.
# (A GUI that receives pose updates while it is still loading the scene can stay blank; the full model avoids
# this by asking the user to press ENTER once the scene is visible - see run.sh.)
# Ready = GUI memory above min_kb and stable (< 2 % change) for 10 s. Gives up after max_s and starts anyway.
min_kb=${1:-1500000}
max_s=${2:-900}
prev=0; stable=0; t=0
echo "Đang chờ Gazebo dựng cảnh 3D (có thể mất vài phút)..."
while (( t < max_s )); do
    rss=$(ps -eo rss,cmd | grep 'gz sim gui' | grep -v grep | awk '{print $1}' | head -1)
    rss=${rss:-0}
    if (( rss > min_kb )) && (( prev > 0 )) && (( (rss > prev ? rss - prev : prev - rss) * 50 < prev )); then
        stable=$((stable + 2))
        (( stable >= 10 )) && { echo "Cảnh 3D đã sẵn sàng sau ${t} giây."; exit 0; }
    else
        stable=0
    fi
    prev=$rss
    sleep 2; t=$((t + 2))
    (( t % 30 == 0 )) && echo "  ... ${t} giây"
done
echo "Hết thời gian chờ (${max_s} giây): vẫn chạy mô phỏng."
