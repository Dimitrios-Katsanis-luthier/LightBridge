# Reproducible standalone Windows .exe builder for LightBridge
$ErrorActionPreference = "Stop"

Write-Host "Running automated tests first..." -ForegroundColor Cyan
python -m unittest discover -s tests -v
if ($LASTEXITCODE -ne 0) {
    throw "Tests failed! Aborting build."
}

if (-not (Test-Path "assets\lightbridge.ico")) {
    Write-Host "Generating application icon..." -ForegroundColor Cyan
    python generate_icon.py
}

Write-Host "Building standalone LightBridge.exe via PyInstaller..." -ForegroundColor Cyan
python -m PyInstaller `
    --noconfirm `
    --clean `
    --onefile `
    --windowed `
    --name "LightBridge" `
    --icon "assets\lightbridge.ico" `
    --add-data "assets;assets" `
    --hidden-import "serial.tools.list_ports" `
    --hidden-import "serial.tools.list_ports_windows" `
    run.py

if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller build failed."
}

Write-Host ""
Write-Host "Build complete! Executable ready at:" -ForegroundColor Green
Write-Host "  $(Resolve-Path 'dist\LightBridge.exe')" -ForegroundColor Green
