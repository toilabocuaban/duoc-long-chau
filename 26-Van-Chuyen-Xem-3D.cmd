@echo off
rem Module 4 - Van chuyen: xem 3D rieng khu 4 tang (Gazebo), tua x10, 1 ca. Dong cua so Gazebo de dung; bao cao phan da chay vao reports\van_chuyen\xem-3d
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0modules\Launch-Module.ps1" -Module van_chuyen -Mode view
