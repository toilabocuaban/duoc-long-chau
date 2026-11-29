@echo off
rem Module 2 - Kho tu dong: chay nhanh khong 3D (khoang 20 phut cho 10 ca) va xuat bao cao vao reports\kho_tu_dong
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0modules\Launch-Module.ps1" -Module kho_tu_dong -Mode fast
