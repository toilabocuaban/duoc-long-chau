@echo off
rem Mo phong tong: 4 module chay cung nhau trong mo hinh toan nha may (mac dinh 3 ca, khoang 5 phut neu da cai PyPy: modules\tong_hop\cai_pypy.sh), bao cao vao reports\tong_hop
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0modules\Launch-Module.ps1" -Module tong_hop -Mode fast
