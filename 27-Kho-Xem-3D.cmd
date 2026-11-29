@echo off
rem Module 2 - Kho tu dong: xem 3D rieng kho tu dong (Gazebo), tua x10, 1 ca. Dong cua so Gazebo de dung; bao cao phan da chay vao reports\kho_tu_dong\xem-3d
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0modules\Launch-Module.ps1" -Module kho_tu_dong -Mode view
