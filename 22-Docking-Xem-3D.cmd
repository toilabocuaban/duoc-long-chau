@echo off
rem Module 1 - Docking: xem 3D rieng khu dock (khong dung kho 9 tang va nha 4 tang)
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0modules\Launch-Module.ps1" -Module docking -Mode view
