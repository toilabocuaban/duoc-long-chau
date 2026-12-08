@echo off
rem Xem 3D toan nha may nhu file 31, phuong an 55 AGV picking (5 tram Bac + 5 tram Tay), bang nang suat theo khu, 1 ca.
rem Dong cua so Gazebo de dung; bao cao phan da chay vao reports\tong_hop\xem-3d-55agv-5bac-5tay
set WSL_UTF8=1
set "R=%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -Command "$r=$env:R.TrimEnd('\'); $l='/mnt/'+$r.Substring(0,1).ToLower()+($r.Substring(2) -replace '\\','/'); wsl.exe -d Gazebo-Ubuntu -u gazebo -- bash ($l+'/modules/tong_hop/run-xem_55agv.sh') view; Read-Host 'Press Enter to close'"
