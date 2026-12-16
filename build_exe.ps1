# 打包托盘版 exe：.\build_exe.ps1
# 产物：dist\MSFS-DSX.exe（单文件，无需安装 Python）
param([string]$Python = ".venv\Scripts\python.exe", [string]$DistPath = "")
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

if (-not (Test-Path $Python)) {
    Write-Host "创建虚拟环境 .venv ..."
    python -m venv .venv
    $Python = ".venv\Scripts\python.exe"
}
& $Python -m pip install -q -r requirements-build.txt
if ($LASTEXITCODE -ne 0) { throw "依赖安装失败" }

Write-Host "1/3 离线自测 ..."
& $Python -X utf8 selftest.py | Select-Object -Last 3
if ($LASTEXITCODE -ne 0) { throw "自测失败，停止打包" }

Write-Host "2/3 生成图标 ..."
New-Item -ItemType Directory -Force build | Out-Null
& $Python -c "from dsx_flight.tray import make_icon; make_icon('ok', 256).save('build/icon.ico', sizes=[(16,16),(24,24),(32,32),(48,48),(64,64),(128,128),(256,256)])"
if ($LASTEXITCODE -ne 0) { throw "图标生成失败" }

Write-Host "3/3 PyInstaller 打包 ..."
$root = (Get-Location).Path
$dist = if ($DistPath) { $DistPath } else { "$root\dist" }
& $Python -m PyInstaller --noconfirm --clean --onefile --windowed --name MSFS-DSX `
    --icon "$root\build\icon.ico" `
    --add-data "$root\dsx_flight\default_config.toml;dsx_flight" `
    --add-data "$root\config.example.toml;." `
    --collect-all SimConnect `
    --collect-all _sounddevice_data `
    --hidden-import pystray._win32 `
    --distpath $dist --workpath "$root\build\work" --specpath "$root\build" `
    "$root\launcher.py"
if ($LASTEXITCODE -ne 0) { throw "打包失败" }
Write-Host "完成：$dist\MSFS-DSX.exe"
