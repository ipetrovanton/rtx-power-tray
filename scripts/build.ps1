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

$version = uv run --frozen python -c "import tomllib; print(tomllib.load(open('pyproject.toml', 'rb'))['project']['version'])"
if ($LASTEXITCODE -ne 0 -or $version -notmatch '^\d+\.\d+\.\d+$') {
    throw "Cannot determine the RTX Power Tray version."
}

# Embed the same version in Windows Error Reporting, the EXE and the MSI.
$versionTuple = $version.Replace(".", ",") + ",0"
New-Item -ItemType Directory -Path build -Force | Out-Null
@"
VSVersionInfo(
  ffi=FixedFileInfo(filevers=($versionTuple), prodvers=($versionTuple), mask=63, flags=0, OS=0x40004, fileType=1, subtype=0, date=(0,0)),
  kids=[StringFileInfo([StringTable('040904B0', [
    StringStruct('FileDescription', 'RTX Power Tray'),
    StringStruct('FileVersion', '$version'),
    StringStruct('ProductName', 'RTX Power Tray'),
    StringStruct('ProductVersion', '$version'),
    StringStruct('OriginalFilename', 'RtxPowerTray.exe')
  ])]), VarFileInfo([VarStruct('Translation', [1033, 1200])])]
)
"@ | Set-Content -LiteralPath build\version.txt -Encoding ASCII

uv run --frozen pyinstaller --noconfirm --clean --onefile --windowed --name RtxPowerTray --version-file build\version.txt --paths src run.py
if ($LASTEXITCODE -ne 0) { throw "EXE build failed. MSI build skipped." }
& $wixExecutable build -arch x64 -d "Version=$version" -o "dist\RtxPowerTray-$version.msi" installer\product.wxs
if ($LASTEXITCODE -ne 0) { throw "MSI build failed." }
