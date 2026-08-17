param(
    [switch]$Clean
)

$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent $PSScriptRoot
Set-Location $projectRoot

if ($Clean) {
    Remove-Item -Recurse -Force build, dist -ErrorAction SilentlyContinue
}

$wixExecutable = Get-Command wix.exe -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source -First 1
if (-not $wixExecutable) {
    $wixExecutable = "C:\Program Files\WiX Toolset v7.0\bin\wix.exe"
}
if (-not (Test-Path $wixExecutable)) {
    throw "WiX Toolset CLI 7 is not installed."
}

uv run pyinstaller --noconfirm --clean --onefile --windowed --name RtxPowerTray --paths src run.py
& $wixExecutable build -arch x64 -o dist\RtxPowerTray-1.0.4.msi installer\product.wxs
