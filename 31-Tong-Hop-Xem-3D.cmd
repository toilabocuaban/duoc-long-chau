@echo off
rem Mo phong tong: xem 3D toan nha may khi ghep 4 module (dock, kho tu dong, sorting, khu 4 tang), tua x10, 1 ca.
rem Khu 4 tang dung ca 4 tang, ve 8% thung / hop thuoc moi nhom va 30% thung dock / sorting, cong nhan 1 model, khoang 12 GB RAM (view_floor, view_ty_le_hang_moi_tang, view_ty_le_thung_dock_sorting, view_gop_cong_nhan trong modules\tong_hop\tong_hop_config.json).
rem Dong cua so Gazebo de dung; bao cao phan da chay vao reports\tong_hop\xem-3d
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0modules\Launch-Module.ps1" -Module tong_hop -Mode view
