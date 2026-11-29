param(
    [ValidateSet('docking','kho_tu_dong','sorting','van_chuyen','tong_hop')][string]$Module='docking',
    [ValidateSet('fast','view')][string]$Mode='fast'
)
# Runs one simulation module inside the Gazebo-Ubuntu WSL distro (see modules/<module>/).
$ErrorActionPreference='Stop'
$distro='Gazebo-Ubuntu'
try {
    $env:WSL_UTF8=1
    [Console]::OutputEncoding=[Text.Encoding]::UTF8
    $root=Split-Path $PSScriptRoot -Parent
    $linuxRoot="/mnt/$($root.Substring(0,1).ToLower())" + (($root.Substring(2)) -replace '\\','/')
    & wsl.exe -d $distro -u gazebo -- bash "$linuxRoot/modules/$Module/run-$Module.sh" $Mode
    if ($LASTEXITCODE -ne 0) { throw "Module $Module failed (exit $LASTEXITCODE)." }
    Write-Host "Report folder: $root\reports\$Module" -ForegroundColor Green
} catch { Write-Host $_ -ForegroundColor Red }
Read-Host 'Press Enter to close'
