param(
    [string]$Port = "COM5"
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
$AppBin    = Join-Path $RepoRoot "ts1_backup\app0.bin"
$SpiffsBin = Join-Path $RepoRoot "ts1_backup\spiffs.bin"
$FullBin   = Join-Path $RepoRoot "ts1_backup\ts1_factory_8mb.bin"

if (-not (Test-Path $FullBin)) {
    Write-Error "Factory backup not found at $FullBin"
    exit 1
}

Write-Host "Restoring original stock Sculpfun TS1 factory firmware to $Port..." -ForegroundColor Yellow
# Extract bootloader + partition table from full backup and restore bootloader, partitions, app0, and spiffs
$BootBin = Join-Path $RepoRoot "ts1_backup\bootloader.bin"
$PartBin = Join-Path $RepoRoot "ts1_backup\partitions.bin"
python -c "d=open(r'$FullBin','rb').read(); open(r'$BootBin','wb').write(d[0x1000:0x8000]); open(r'$PartBin','wb').write(d[0x8000:0x9000])"

python -m esptool --port $Port --baud 230400 write-flash `
    0x1000   $BootBin `
    0x8000   $PartBin `
    0x10000  $AppBin `
    0x710000 $SpiffsBin

if ($LASTEXITCODE -eq 0) {
    Write-Host "Original Sculpfun TS1 factory firmware restored!" -ForegroundColor Green
}
