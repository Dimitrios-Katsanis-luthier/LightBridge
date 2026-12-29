param(
    [switch]$SkipCompile
)

$ErrorActionPreference = "Stop"

$RootDir    = Split-Path -Parent $PSScriptRoot
$BuildDir   = Join-Path $RootDir "build"
$DistDir    = Join-Path $RootDir "dist"
$FlasherDir = $PSScriptRoot
$Version    = "2.5.3"

if (-not $SkipCompile) {
    Write-Host "1/3 Compiling LightBridgeTS1 v$Version..." -ForegroundColor Cyan
    powershell -ExecutionPolicy Bypass -File (Join-Path $RootDir "build_ts1.ps1")
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}

New-Item -ItemType Directory -Force -Path $DistDir | Out-Null
$MergedBin = Join-Path $DistDir "LightBridgeTS1_v${Version}_merged.bin"

Write-Host "2/3 Creating merged single-file ESP32 binary ($MergedBin)..." -ForegroundColor Cyan
py -3 -m esptool --chip esp32 merge-bin -o $MergedBin `
    --flash-mode dio --flash-size 8MB `
    0x1000  (Join-Path $BuildDir "LightBridgeTS1.ino.bootloader.bin") `
    0x8000  (Join-Path $BuildDir "LightBridgeTS1.ino.partitions.bin") `
    0x10000 (Join-Path $BuildDir "LightBridgeTS1.ino.bin")
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

$BootBin = Join-Path $BuildDir "LightBridgeTS1.ino.bootloader.bin"
$PartBin = Join-Path $BuildDir "LightBridgeTS1.ino.partitions.bin"
$AppBin  = Join-Path $BuildDir "LightBridgeTS1.ino.bin"

$IconPath = Join-Path (Split-Path -Parent $RootDir) "assets\lightbridge.ico"
$PyArgs = @(
    "-3", "-m", "PyInstaller",
    "--noconfirm", "--clean", "--onefile", "--windowed",
    "--name", "LightBridgeTS1_v${Version}_Flasher",
    "--distpath", $DistDir,
    "--workpath", (Join-Path $BuildDir "pyi_flasher"),
    "--specpath", (Join-Path $BuildDir "pyi_flasher"),
    "--add-data", "${BootBin};firmware",
    "--add-data", "${PartBin};firmware",
    "--add-data", "${AppBin};firmware",
    "--collect-all", "esptool",
    "--hidden-import", "serial.tools.list_ports",
    "--exclude-module", "numpy",
    "--exclude-module", "PIL",
    "--exclude-module", "scipy",
    "--exclude-module", "matplotlib",
    "--exclude-module", "pytest"
)
if (Test-Path $IconPath) {
    $PyArgs += @("--icon", $IconPath, "--add-data", "${IconPath};.")
}
$PyArgs += (Join-Path $FlasherDir "LightBridgeTS1_Flasher.py")

Write-Host "3/3 Building standalone Windows Flasher EXE..." -ForegroundColor Cyan
& py @PyArgs
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host "Done! Release artifacts in ${DistDir}:" -ForegroundColor Green
Get-ChildItem $DistDir | Select-Object Name, Length | Format-Table -AutoSize
