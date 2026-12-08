@echo off
rem Xem 3D rieng quy trinh xuat thanh pham: AGV lay trolley thanh pham tai tram picking (tang 2-4), di thang xuong tang 1,
rem chay theo lan toi diem tha AGV cua dock va ha trolley; 8 AGV (2 xe / thang), 50 trolley / gio, tua x5.
rem Dong cua so Gazebo de dung.
set WSL_UTF8=1
set "R=%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -Command "$r=$env:R.TrimEnd('\'); $l='/mnt/'+$r.Substring(0,1).ToLower()+($r.Substring(2) -replace '\\','/'); wsl.exe -d Gazebo-Ubuntu -u gazebo -- bash ($l+'/modules/tong_hop/run-thanh_pham.sh'); Read-Host 'Press Enter to close'"
