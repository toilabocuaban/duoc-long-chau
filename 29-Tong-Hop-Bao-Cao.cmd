@echo off
rem Mo phong tong: 4 module chay cung nhau trong mo hinh toan nha may (khoang 15 phut cho 10 ca), bao cao vao reports\tong_hop
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0modules\Launch-Module.ps1" -Module tong_hop -Mode fast
