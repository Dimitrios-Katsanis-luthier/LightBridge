param(
    [string]$Port = "",
    [switch]$Flash
)

$ErrorActionPreference = "Stop"

$SketchDir = Join-Path $PSScriptRoot "LightBridgeTS1"
$BuildDir  = Join-Path $PSScriptRoot "build"

# Verified Sculpfun Screen V1.1 (ST7796 320x480 SPI TFT, VSPI 40MHz) + LVGL v8 config
$ExtraFlags = @(
    "-O2",
    "-DUSER_SETUP_LOADED=1",
    "-DST7796_DRIVER=1",
    "-DTFT_WIDTH=320",
    "-DTFT_HEIGHT=480",
    "-DTFT_MISO=19",
    "-DTFT_MOSI=23",
    "-DTFT_SCLK=18",
    "-DTFT_CS=25",
    "-DTFT_DC=33",
    "-DTFT_RST=27",
    "-DSPI_FREQUENCY=40000000",
    "-DLOAD_GLCD=1",
    "-DLOAD_FONT2=1",
    "-DLV_CONF_INCLUDE_SIMPLE",
    "-I`"$SketchDir`""
) -join " "

$Fqbn = "esp32:esp32:esp32:FlashSize=8M,PartitionScheme=default_8MB,CPUFreq=240,FlashMode=dio,UploadSpeed=230400"

Write-Host "Compiling LightBridgeTS1 v2.5.2 (-O2 40MHz DMA + Coalesced WS + 8s WDT)..." -ForegroundColor Cyan
arduino-cli compile `
    --fqbn $Fqbn `
    --output-dir $BuildDir `
    --build-property "compiler.c.extra_flags=$ExtraFlags" `
    --build-property "compiler.cpp.extra_flags=$ExtraFlags" `
    $SketchDir

if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

$BinPath = Join-Path $BuildDir "LightBridgeTS1.ino.bin"
Write-Host "Build succeeded: $BinPath" -ForegroundColor Green

if ($Flash) {
    if (-not $Port) {
        $p = (Get-CimInstance Win32_PnPEntity | Where-Object { $_.Name -match 'CH340.*(COM\d+)' } | Select-Object -First 1).Name
        if ($p -match '(COM\d+)') { $Port = $Matches[1] }
        else { Write-Error "CH340 COM port not found!"; exit 1 }
    }
    Write-Host "Flashing LightBridgeTS1 to $Port at 230400 baud..." -ForegroundColor Yellow
    python -m esptool --port $Port --baud 230400 write-flash `
        0x1000  (Join-Path $BuildDir "LightBridgeTS1.ino.bootloader.bin") `
        0x8000  (Join-Path $BuildDir "LightBridgeTS1.ino.partitions.bin") `
        0x10000 (Join-Path $BuildDir "LightBridgeTS1.ino.bin")
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    Write-Host "Flash complete! TS1 is rebooting." -ForegroundColor Green
}
