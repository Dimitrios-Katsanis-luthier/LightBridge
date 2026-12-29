# LightBridge TS1 — Custom Open-Source Firmware for Sculpfun TS1

**Unofficial, clean-room open-source LVGL v8 firmware and modern WebUI for the Sculpfun TS1 Touchscreen (`Sculpfun Screen V1.1`), adding native Direct Wi-Fi GRBL TCP (`:23`), LightBridge (`:8080`), persistent NVS Wi-Fi credentials, Control-linked framing laser power, working Go To X/Y, live GRBL Console, and Dark/Light UI.**

- **Current Version:** `v2.5.3` (Stock Feature Reference: `VER 1.1.32`)
- **Supported Hardware:** Sculpfun TS1 (`Sculpfun Screen V1.1` PCB — ESP32-WROOM-32U 8 MB Flash + untouched stock STM32F402RCT6 USB-A Host bridge + ST7796S 480×320 SPI TFT + FT6336U I2C capacitive touch)
- **License:** MIT — see [../LICENSE](../LICENSE)

> **⚠️ IMPORTANT — READ BEFORE FLASHING:** Please read the [**Risks & Safety Disclaimer**](#-risks--safety-disclaimer) below and **always back up your factory 8 MB flash first**.

---

## 📸 Screenshots

### Touchscreen Menus (480×320 — Slate-Grey Dark & Light UI)

<p align="center">
  <img src="docs/screenshots/ts1_touch_menus.png" alt="TS1 Touchscreen Menus — Home, Control, Files, Set Up in Dark and Light Modes" width="880" />
</p>

### Touchscreen Control, Live GRBL Console, Big-Font Keyboard & File Browser

<p align="center">
  <img src="docs/screenshots/ts1_control_console.png" alt="TS1 Control Screen with Go To & Live GRBL Console" width="880" />
</p>

<p align="center">
  <img src="docs/screenshots/ts1_keyboard_files.png" alt="TS1 Full-Screen Keyboard (Light & Dark) and File Browser" width="880" />
</p>

### Modern Self-Contained WebUI (Dark & Light Mode)

<p align="center">
  <img src="docs/screenshots/webui_overview.png" alt="TS1 Modern WebUI — Control, SD Files, Framing, Engraving Progress, GRBL Settings, Dark & Light Mode" width="900" />
</p>

### Windows One-Click Flasher & Factory Backup Tool

<p align="center">
  <img src="docs/screenshots/ts1_flasher_ui.png" alt="LightBridge TS1 Flasher — Dark UI Matching TS1 Touchscreen" width="760" />
</p>

---

## ✨ What's Improved Over Stock Firmware (`VER 1.1.32`)

| Feature | Stock `1.1.32` | LightBridge TS1 `v2.5.3` |
| --- | --- | --- |
| **Wi-Fi Password Persistence** | Frequently drops / asks to rescan & re-enter password | Saved permanently in ESP32 NVS (`lbts1`) with auto-reconnect and zero radio sleep |
| **Native Direct Wi-Fi GRBL Streaming** | Not supported (must export & upload files manually) | **Native TCP Port `:23`** (direct Ethernet/TCP GRBL) **+ Port `:8080`** (LightBridge VCP & Sculpfun mobile app compatible) |
| **Adjustable Framing Laser & Safety Toggle** | Fixed bright beam, cannot disable or lower power | **Follows Control → Laser ON/OFF** (defaults **OFF** `M5/S0`); adjustable **`0.1%–5.0%`** aiming power (`$30` aware); quick **Laser ON/OFF** toggle also right under Frame in WebUI Files |
| **Continuous Framing + Instant Clean Stop** | No continuous toggle / buffers extra laps | **Continuous** checkbox under Frame; **Stop** uses non-alarm Feed Hold (`!`) → clean flush → auto `$X` unlock (zero extra laps, zero `error:9`) |
| **Working "Go To X, Y", Live `X / Y / S` & 3 Jog Speeds** | Missing Go To / coordinates stuck at `0.0` / 2 jog speeds | Dedicated **Go To X, Y** numeric keypad, live **`X` / `Y` / `S`** (laser PWM power) telemetry on both TS1 & WebUI, and **Slow / Medium / Fast** (`2000 / 6000 / 11000 mm/min`) jog speeds |
| **Live GRBL Console** | WebUI only | Built-in **Touchscreen Console** (quick buttons `?`, `$I`, `$$`, `$H`, `$X`, `Clear` + keyboard) + **Inline WebUI Console** |
| **UI Theme & Languages** | Light theme only | Live **Slate-Grey Dark / Light UI** toggle, 4× supersampled icons, 7 languages (EN, 简体中文, FR, DE, ES, IT, PL) |
| **SD File Browser, 2D Preview & Progress** | Slow scrolling filenames, no ETA, no preview | 6-file grid with smooth Up/Down page nav, **live 2D G-Code Vector Preview** (burn paths, rapid travel, Frame box & `W × H mm` bounds) in WebUI Files tab, **Elapsed + Remaining** ETA, live Power/Speed overrides |
| **Dual-Mode Wi-Fi (STA + Editable AP)** | Fixed AP name | Clean **STA / AP** two-tab UI with tap-to-edit **AP Name** and Show/Hide password toggle |

---

## ⚠️ Risks & Safety Disclaimer

**Flashing unofficial custom firmware carries real risks. By downloading or flashing this firmware, you accept full responsibility:**

1. **Manufacturer Warranty Void:** Replacing the factory ESP32 firmware with unofficial open-source firmware voids your Sculpfun TS1 warranty and is **not affiliated with, endorsed by, or supported by Sculpfun**.
2. **Hardware Revision Risk (Potential Brick / Blank Screen):** This firmware is built and hardware-verified specifically for PCB revision **`Sculpfun Screen V1.1`** (ESP32-WROOM-32U 8 MB flash + ST7796S SPI TFT + FT6336U touch + STM32F402RCT6 USB-A bridge). If your TS1 uses a different display controller, touch chip, or PCB pinout, flashing may produce a black screen or non-functional touch until you restore your factory backup.
3. **Always Back Up Your 8 MB Factory Flash FIRST:** Do **not** skip Step 1 in the flasher tool. Save a complete 8 MB dump (`ts1_factory_8mb_backup.bin`) before writing anything to the ESP32. That backup lets you return to 100% original factory firmware at any time.
4. **NEVER Flash or Modify the STM32F402 Chip:** This project **only** flashes the ESP32 over the USB-C port. The onboard STM32F402RCT6 USB-A Host bridge runs untouched factory firmware. Never hold the hardware update button (`GPIO 35`) during boot and never attempt to reflash the STM32.
5. **Laser Fire & Eye Safety:**
   - **Never leave a laser engraver unattended while powered or running.**
   - **Always wear certified laser safety goggles** matching your diode's wavelength (e.g., 450 nm) whenever the laser is powered on, including during low-power focusing or framing.
   - Always verify your GRBL **`$30`** (`S-Value Max`, typically `1000` on Sculpfun S9) matches the TS1 WebUI Settings so `0.5%` aiming power sends `S5` (not a higher power).
   - Unplug the laser machine completely while flashing the TS1 over USB-C.
6. **Power Interruption During Flashing:** Unplugging USB-C mid-flash will leave the ESP32 unbootable until reflashed cleanly (recoverable via USB-C since the ESP32 ROM bootloader is read-only).

---

## 🛠️ How to Flash (Step-by-Step)

### Prerequisites
1. **Windows 10 / 11 PC** (or macOS/Linux for CLI `esptool`).
2. **Data-capable USB-C cable** (charge-only cables will not detect a COM port).
3. **12V DC power supply** (optional on some PCs, recommended if your TS1 screen doesn't power up cleanly from USB-C alone — **keep the laser machine unplugged from the TS1 USB-A port while flashing**).
4. **CH340 USB-Serial Driver** (Windows): If no `USB-SERIAL CH340 (COMx)` port appears in Device Manager, install the official WCH **CH341SER** driver.

---

### Method A — One-Click Windows GUI Flasher App (Recommended)

Download **`LightBridgeTS1_v2.5.3_Flasher.exe`** from the [**GitHub Releases**](https://github.com/Dimitrios-Katsanis-luthier/LightBridge/releases) page (it bundles `esptool`, `pyserial`, and the verified `v2.5.3` firmware — no Python or Arduino IDE required).

1. **Unplug the laser** from the TS1's USB-A port and connect the TS1's **USB-C port** to your PC.
2. Launch **`LightBridgeTS1_v2.5.3_Flasher.exe`** (or run from source: `python ts1_firmware/flasher/LightBridgeTS1_Flasher.py`).
3. Confirm your **`USB-SERIAL CH340 (COMx)`** port is selected (click **Refresh** if needed).
4. **Step 1 — Back Up Factory Firmware (Mandatory for Safety):**
   - Click **`Backup Factory`** (`STEP 1`) and save `ts1_factory_8mb_backup.bin` somewhere safe (~5 minutes at `230400` baud).
   - Do **not** unplug USB-C until it reports success.
5. **Step 2 — Flash LightBridge TS1 Firmware:**
   - Click **`Flash Firmware`** (`STEP 2`), read and confirm the safety prompt (~45 seconds).
   - When flashing finishes with `Hash of data verified`, the TS1 automatically reboots into the new UI!

#### How to Restore Original Factory Firmware Anytime
1. Open **`LightBridgeTS1_v2.5.3_Flasher.exe`**, select your CH340 COM port.
2. Click **`Restore Stock`** (`RESTORE`) and pick your saved `ts1_factory_8mb_backup.bin` (~5 minutes).

---

### Method B — Command Line (`esptool` — Windows / macOS / Linux)

Install Python 3 and `esptool`:
```bash
pip install esptool
```

1. **Back up your 8 MB factory flash first** (replace `COM7` with your port, e.g. `/dev/ttyUSB0` on Linux):
   ```bash
   python -m esptool --chip esp32 --port COM7 --baud 230400 read-flash 0x0 0x800000 ts1_factory_8mb_backup.bin
   ```
2. **Flash the single merged firmware binary** (`LightBridgeTS1_v2.5.3_merged.bin` from Releases):
   ```bash
   python -m esptool --chip esp32 --port COM7 --baud 230400 write-flash --flash-mode dio --flash-size 8MB 0x0 LightBridgeTS1_v2.5.3_merged.bin
   ```
3. **Restore factory firmware (if ever needed):**
   ```bash
   python -m esptool --chip esp32 --port COM7 --baud 230400 write-flash 0x0 ts1_factory_8mb_backup.bin
   ```

---

### Method C — Build From Source (Arduino CLI)

Everything needed to compile from source is included in this repository (pre-generated icons, Chinese font, and gzipped WebUI headers are already in `ts1_firmware/LightBridgeTS1/`).

**Required Arduino libraries (`esp32` board core v2.0.x):**
- `TFT_eSPI`
- `lvgl` (`v8.3.x`)
- `WebSockets` (Markus Sattler `WebSocketsServer`)

```powershell
# Compile only
powershell -ExecutionPolicy Bypass -File ts1_firmware\build_ts1.ps1

# Compile and flash directly to auto-detected CH340 COM port
powershell -ExecutionPolicy Bypass -File ts1_firmware\build_ts1.ps1 -Flash

# Build merged .bin + standalone Windows Flasher EXE
powershell -ExecutionPolicy Bypass -File ts1_firmware\flasher\build_flasher.ps1
```

---

## 🚀 First-Time Setup After Flashing

1. **Connect Wi-Fi:** On the TS1 go to **Set Up → Wi-Fi → STA**, tap **Scan Wi-Fi**, select your 2.4 GHz network, enter your password, and tap **Connect** (your credentials are saved permanently in NVS).
2. **Connect Your Laser:** Power your TS1 via 12V and plug your powered-on GRBL laser (e.g. Sculpfun S9) into the TS1's **USB-A** port. The Home **Connect** button turns green (**Connected**) and the header shows **Idle** (or **Alarm** if homing `$22=1` is enabled — press **Home** `$H` first!).
3. **Open the Modern WebUI:** Visit `http://<TS1-IP>/` (or `http://SCULPFUN_TS1.local/`) in any browser on your phone or PC.
4. **Direct Ethernet/TCP Connection from Desktop Laser Software:**
   - Connect directly to `<TS1-IP>` on **TCP Port `23`** (native Ethernet/TCP GRBL — zero Virtual COM Port required!), **or**
   - Use **LightBridge** on Windows pointed at `<TS1-IP>:8080` if your desktop software only supports COM ports.
5. **Safe Framing Workflow:**
   - Always **Home (`$H`)** first if hard limits (`$21=1`) are enabled.
   - To trace a frame **without firing the laser**, leave **Control → Laser** **OFF (blue)**.
   - To trace a frame **with a low-power aiming dot**, turn **Control → Laser** **ON (green)** and adjust power (`0.1%–5.0%`) while wearing laser safety glasses.

---

## Verified Hardware Pinout (`Sculpfun Screen V1.1`)

| Subsystem | Pins / Settings |
| --- | --- |
| **ST7796S 3.5" 480×320 TFT** | VSPI @ 40 MHz DMA — `SCLK=18, MISO=19, MOSI=23, CS=25, DC=33, RST=27`, Rotation 3, `invertDisplay(true)` |
| **Backlight** | `GPIO 5` active-LOW PWM (through `C04F` inverter) |
| **FT6336U Capacitive Touch** | I2C `0x38` @ 100 kHz — `SDA=0, SCL=4` |
| **MicroSD Card** | HSPI — `SCLK=14, MISO=12, MOSI=13, CS=15` |
| **Buzzer** | `GPIO 22` active-HIGH |
| **STM32F402 USB-A Host Bridge** | `UART2` `115200 8N1` (`RX=16, TX=17`), `BOOT0=GPIO 21` (open-drain `HIGH` = run), `NRST=GPIO 26` (open-drain pulsed `LOW 100ms → HIGH` to re-enumerate USB-A) |
