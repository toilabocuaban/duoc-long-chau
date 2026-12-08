@echo off
rem Mo sau khi File 31 hoac 32 da hien canh Gazebo. Go so 1-7 roi Enter.
set WSL_UTF8=1
wsl.exe -d Gazebo-Ubuntu -u gazebo --cd "%~dp0." -- bash modules/tong_hop/run-goc_quay.sh
if errorlevel 1 (
    pause
    exit /b 1
)
