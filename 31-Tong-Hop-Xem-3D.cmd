@echo off
rem Mo phong tong: xem 3D toan nha may khi ghep 4 module (dock, kho tu dong, sorting, khu 4 tang), tua x10, 1 ca.
rem Khu 4 tang dung du 1 tang (view_floor trong modules\tong_hop\tong_hop_config.json), mo phong van chay du 4 tang.
rem Dong cua so Gazebo de dung; bao cao phan da chay vao reports\tong_hop\xem-3d
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0modules\Launch-Module.ps1" -Module tong_hop -Mode view
