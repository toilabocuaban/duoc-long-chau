@echo off
rem Module 4 - Van chuyen (AGV khu 4 tang, khu boc thung sau sorting, khu boc thung sau xuat kho, khu picking + dong goi): chay nhanh khong 3D (khoang 7 phut cho 10 ca) va xuat bao cao vao reports\van_chuyen
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0modules\Launch-Module.ps1" -Module van_chuyen -Mode fast
