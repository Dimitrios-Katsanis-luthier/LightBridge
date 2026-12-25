# LightBridge

<p align="center">
  <img src="assets/lightbridge.png" alt="LightBridge Logo" width="96" />
</p>

**Open-source, auditable Wi-Fi to Virtual COM Port bridge for GRBL & Wi-Fi laser engravers.**

Connect Wi-Fi-enabled laser machines to any USB/COM-based desktop laser control software without trusting closed-source virtual COM utilities—and without disabling **Windows 10/11 Secure Boot**.

> **Full Step-by-Step Documentation:** Read the complete [**User Manual (MANUAL.md)**](MANUAL.md) for driver setup, brand-by-brand guides (Sculpfun, MKS/FluidNC, Ortur, Atomstack, Longer, xTool, Creality Falcon, DIY ESP8266/ESP32), Raspberry Pi Remote USB setup, CLI usage, and troubleshooting.
>
> **Bonus — Custom Open-Source Firmware for Sculpfun TS1:** Have a **Sculpfun TS1** touchscreen? Check out [**LightBridge TS1 Firmware (`ts1_firmware/`)**](ts1_firmware/README.md) — a clean-room LVGL v8 touchscreen UI + modern WebUI with native Direct Wi-Fi GRBL TCP (`:23`), persistent Wi-Fi, Control-linked framing laser power, working Go To X/Y, live GRBL Console, and a one-click Windows Flasher & 8 MB Factory Backup app!

---

## Features

- **100% Open-Source & Auditable:** Clean, readable Python source code with a single runtime dependency (`pyserial`), zero telemetry, and a one-command build script (`build_exe.ps1`) so you can verify and compile `LightBridge.exe` yourself.
- **Secure Boot Safe on Windows 10/11:** Emulates a standard USB 2.0 CDC-ACM serial adapter locally over USB/IP (`127.0.0.1`) using the open-source, Microsoft-signed **`usbip-win2`** driver + Windows' own inbox **`usbser.sys`** driver—creating a genuine `USB Serial Device (COMx)` without Test-Signing Mode or BIOS changes.
- **Universal Multi-Brand Support:**
  - **Raw TCP & Telnet GRBL** (with smart Telnet IAC filtering & `TCP_NODELAY`)
  - **WebSocket GRBL (`ws://`)** (pure-Python RFC 6455 client for FluidNC, MKS DLC32, ESP3D-WebUI, Grbl_ESP32, `ESP8266-SerialWebSocket`)
  - **xTool Wi-Fi HTTP Translator** (`/cmd`, `/cnc/data`, `/progress`, `/getmachinetype`)
  - **Remote USB over Wi-Fi (`usbipd`)** — native USB-over-Wi-Fi for Creality Falcon or *any* USB-only / locked-Wi-Fi laser via a Raspberry Pi or Linux mini-PC
- **Built-in Wi-Fi Laser Scanner:** Parallel LAN discovery across ports `23`, `81`, `8080`, `8899`, and `2323` with automatic protocol fingerprinting.
- **Multi-Laser Profiles & Live GRBL Console:** Save, switch, and remove multiple laser setups; inspect live TX/RX traffic and throughput when needed.

---

## Brand & Controller Compatibility

| Brand / Controller | Mode / Transport | Default Port | Notes |
| --- | --- | --- | --- |
| **Sculpfun (Built-in Wi-Fi)** (`SF-A9`, `iCube`, `S30 Ultra`) | `TCP / Telnet` (`Auto`) | `23` (or `8080` / `8847`) | AP IP is typically `192.168.4.1`, or use your router STA IP |
| **Ortur / Atomstack / AlgoLaser / Longer** | `TCP / Telnet` (`Auto`) | `23` or `8080` | Standard GRBL serial-over-TCP |
| **MKS DLC32 / FluidNC / Grbl_ESP32 / ESP3D** (TwoTrees, Longer Ray5, Atomstack, Ortur) | `WebSocket GRBL` (`/`) | `81` | Built-in RFC 6455 WebSocket bridge (strips ESP3D metadata frames cleanly) |
| **DIY ESP8266 / ESP32 Bridge** (`ESP8266-SerialTelnet`, `esp-link`) | `TCP / Telnet` (`Auto`) | `23` | Works with any GRBL board upgraded with an ESP8266/ESP32 UART bridge |
| **USR-WIFI232 / HLK-RM04** | `TCP / Telnet` (`Raw TCP`) | `8899` | Transparent UART-to-WiFi industrial modules |
| **xTool D1 / D1 Pro / S1** (V1 Wi-Fi firmware) | `xTool HTTP` | `8080` | Translates standard GRBL serial commands to xTool's local HTTP API |
| **Creality Falcon** (`Falcon2`, `Falcon A1 / A1 Pro`) & **Any USB-only brand** | **Remote USB over Wi-Fi** (or experimental `WebSocket :8080/ws`) | `3240` (USB/IP) / `8080` | Stock Falcon Wi-Fi uses a closed protocol; Remote USB over Wi-Fi via a Raspberry Pi running `usbipd` exposes the native USB port over Wi-Fi |

---

## Quick Start (Windows 10 / 11)

### 1. One-Time Open-Source Driver Setup
Install the open-source, Microsoft-signed **`usbip-win2`** driver once (required for Built-in Virtual USB COM & Remote USB modes):
- Download the latest `.msi` from **https://github.com/vadimgrn/usbip-win2/releases**

*(Alternative: if you already use a virtual COM pair tool like **SerialLoom** or **com0com**, select **Existing COM Pair** inside LightBridge.)*

### 2. Launch LightBridge
- Run **`dist/LightBridge.exe`**, or launch directly from source:
  ```powershell
  pip install -r requirements.txt
  python run.py
  ```

### 3. Connect Your Laser
1. Select a **Brand** or **Quick Port**, or click **Scan Wi-Fi** to find your laser automatically.
2. Click **Test Laser** to confirm the laser responds.
3. Click **Connect & Create Virtual COM**.
4. Select the reported **`COMx`** port in your desktop laser control software just like a USB cable.

---

## Remote USB over Wi-Fi Setup (Creality Falcon or Any USB Laser)

Plug any USB laser into a Raspberry Pi (e.g. Pi Zero 2 W) on your local Wi-Fi and run:

```bash
sudo apt install usbip
sudo modprobe usbip-host
sudo usbipd -D
usbip list -l          # Note your laser's busid, e.g. 1-1
sudo usbip bind -b 1-1
```

In **LightBridge**, choose **Any Brand (Remote USB)**, enter the Pi's IP, click **List USB**, and click **Connect & Create Virtual COM**.

---

## Headless CLI Mode

```powershell
# Scan Wi-Fi network for lasers
python run.py --scan

# TCP / Telnet GRBL
python run.py --cli --host 192.168.1.50 --port 23 --transport tcp

# WebSocket GRBL (FluidNC / MKS DLC32 / ESP3D)
python run.py --cli --host 192.168.1.51 --port 81 --transport websocket --ws-path /

# xTool Wi-Fi HTTP
python run.py --cli --host 192.168.1.52 --port 8080 --transport xtool_http

# Remote USB over Wi-Fi (Raspberry Pi usbipd)
python run.py --cli --host 192.168.1.60 --port 3240 --backend remote_usbip --busid 1-1
```

---

## Build from Source & Run Tests

```powershell
# Run all automated tests (no laser hardware required)
python -m unittest discover -s tests -v

# Regenerate app icon (optional, requires Pillow)
python generate_icon.py

# Build standalone dist\LightBridge.exe
.\build_exe.ps1
```

## License

MIT — see [LICENSE](LICENSE).
