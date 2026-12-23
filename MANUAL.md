# LightBridge User Manual

**Version:** 2.0.0  
**License:** MIT (Open-Source)  
**Repository:** https://github.com/Dimitrios-Katsanis-luthier/LightBridge

---

## Table of Contents

1. [Safety Notice](#1-safety-notice)
2. [What LightBridge Does & How It Works](#2-what-lightbridge-does--how-it-works)
3. [System Requirements & One-Time Driver Setup](#3-system-requirements--one-time-driver-setup)
4. [First-Time Quick Start](#4-first-time-quick-start)
5. [User Interface Overview](#5-user-interface-overview)
6. [Brand & Controller Setup Guides](#6-brand--controller-setup-guides)
   - [Sculpfun (Built-in Wi-Fi)](#61-sculpfun-built-in-wi-fi)
   - [MKS DLC32 / FluidNC / Grbl_ESP32 / ESP3D](#62-mks-dlc32--fluidnc--grbl_esp32--esp3d)
   - [Ortur / Atomstack / AlgoLaser / Longer](#63-ortur--atomstack--algolaser--longer)
   - [xTool Wi-Fi (D1 / D1 Pro / S1)](#64-xtool-wi-fi-d1--d1-pro--s1)
   - [Creality Falcon & Any USB-Only Brand (Remote USB over Wi-Fi)](#65-creality-falcon--any-usb-only-brand-remote-usb-over-wi-fi)
   - [DIY ESP8266-01 / ESP32 Serial-to-Wi-Fi Upgrade](#66-diy-esp8266-01--esp32-serial-to-wi-fi-upgrade)
   - [USR-WIFI232 / HLK-RM04 Serial Modules](#67-usr-wifi232--hlk-rm04-serial-modules)
7. [Managing Multiple Laser Profiles](#7-managing-multiple-laser-profiles)
8. [Live GRBL Console & Diagnostics](#8-live-grbl-console--diagnostics)
9. [Command-Line (Headless CLI) Reference](#9-command-line-headless-cli-reference)
10. [Troubleshooting & FAQ](#10-troubleshooting--faq)
11. [Building From Source & Auditing the Code](#11-building-from-source--auditing-the-code)

---

## 1. Safety Notice

> **WARNING — LASER FIRE & EYE HAZARD**  
> Wireless communication makes it convenient to control a laser from across a workshop, **never** from another building or unattended. Always:
> - Remain physically present with clear line-of-sight to the laser while it is operating.
> - Keep an emergency stop button or main power switch immediately accessible.
> - Wear certified laser safety glasses matched to your laser's wavelength.
> - Verify Wi-Fi signal strength before running long or high-density raster jobs.

LightBridge is distributed under the MIT License **"AS IS"**, without warranty of any kind.

---

## 2. What LightBridge Does & How It Works

Many desktop laser control applications expect a local serial **COM port** (as if the laser were connected by a USB cable), while many laser controllers and DIY Wi-Fi modules communicate over a local **Wi-Fi network** (Raw TCP, Telnet, WebSocket, or HTTP).

**LightBridge** bridges that gap transparently:

```text
[ Your Laser Control Software ]
              │  (Standard Serial COMx, e.g. COM7)
              ▼
[ Windows Built-in usbser.sys ]  ◄── Microsoft-signed inbox driver
              │
[ usbip-win2 Virtual USB Bus  ]  ◄── Open-source, Microsoft-signed driver
              │  (Localhost USB/IP CDC-ACM)
[        LightBridge          ]  ◄── 100% open-source Python app (zero telemetry)
              │  (Wi-Fi: TCP / Telnet / WebSocket / HTTP)
              ▼
[     Your Wi-Fi Laser        ]
```

### Why This Architecture Is Safer Than Legacy Virtual COM Tools
- **Zero closed-source kernel drivers:** You do not have to install opaque third-party virtual serial drivers.
- **Windows 10/11 Secure Boot compatible:** Legacy open-source tools like `com0com` require disabling Secure Boot or enabling Test-Signing Mode on Windows 11. LightBridge emulates a standard USB 2.0 CDC-ACM serial device and attaches it through the Microsoft-signed **`usbip-win2`** driver so Windows loads its own built-in **`usbser.sys`** driver.
- **Low-latency streaming:** Uses `TCP_NODELAY` (disabling the Nagle delay) and TCP keepalive probes to prevent stuttering during engraving and to recover cleanly from brief Wi-Fi blips.

---

## 3. System Requirements & One-Time Driver Setup

### Requirements
- **Operating System:** Windows 10 or Windows 11 (64-bit)
- **Network:** PC and laser on the same local Wi-Fi network (most ESP8266/ESP32 laser modules use **2.4 GHz Wi-Fi**)
- **Runtime:**
  - Using **`LightBridge.exe`**: No Python installation required.
  - Running from source: Python 3.10+ and `pyserial` (`pip install -r requirements.txt`).

### One-Time Virtual COM Driver Setup (Choose Option A or Option B)

#### Option A — Built-in Virtual USB COM (Recommended, Secure Boot Safe)
1. Download and run the latest `.msi` installer from the official open-source **`usbip-win2`** repository:  
   **https://github.com/vadimgrn/usbip-win2/releases**
2. Launch LightBridge and verify the green indicator in the **Virtual COM Mode** section shows **`usbip-win2 Ready`**.
3. *(Note)* Depending on your Windows user permissions, attaching a virtual USB device may require running LightBridge **as Administrator** (right-click `LightBridge.exe` → **Run as administrator**).

#### Option B — Existing Virtual COM Pair (`SerialLoom` or `com0com`)
If you already have a null-modem COM port pair (for example `COM10 ↔ COM11` created by **SerialLoom** or **com0com**):
1. Select **Existing COM Pair** in LightBridge.
2. Choose one end of the pair (e.g. `COM11`) in LightBridge.
3. Choose the other end (e.g. `COM10`) in your laser control software.

---

## 4. First-Time Quick Start

LightBridge starts with a clean, global slate (no pre-saved lasers or brands).

1. **Power on your laser** and make sure it is connected to your 2.4 GHz Wi-Fi (or your PC is connected to the laser's Wi-Fi Access Point).
2. **Launch LightBridge** (`LightBridge.exe` or `python run.py`).
3. **Locate your laser:**
   - Click **Scan Wi-Fi** to scan your local subnet automatically across ports `23`, `81`, `8080`, `8899`, and `2323`. Double-click your laser in the results list to auto-fill IP, Port, and Transport.
   - **Or** pick a preset from the **Brand** or **Quick Port** dropdowns and enter your laser's IP address manually.
4. **Verify communication:** Click **Test Laser**. You should see a green confirmation with your laser's latency and reply (for example `<Idle|MPos:0.000,0.000,0.000>`).
5. **Save your laser (optional):** Click **Save** in the top-right corner and give your machine a name (e.g. `Workshop Laser`).
6. **Start the Virtual COM port:** Click **Connect & Create Virtual COM**.
   - The status strip turns green and displays the new port name (e.g. **`COM7 Ready — Select COM7 in your laser software`**).
   - Click **Copy COM** if you want the port name on your clipboard.
7. **Connect in your laser software:** Open your desktop laser software, choose a standard **GRBL (Serial/USB)** device, select **`COM7`** at **`115200`** baud, and control your laser normally.
8. **When finished:** Click **Disconnect & Remove Virtual COM** (or simply close LightBridge) to detach the virtual COM port cleanly.

---

## 5. User Interface Overview

| Area | Controls & Purpose |
| --- | --- |
| **Top Bar (Right)** | **Laser** profile selector, **New** (create blank profile), **Save** (save current settings), **Remove** (delete selected profile). |
| **Status Strip** | Live connection status dot (Gray = Idle, Amber = Connecting, Green = Ready), assigned `COMx` badge, **Copy COM** button, and live `TX / RX` byte & throughput counters. |
| **Connection Card** | **Brand** preset dropdown, **Quick Port** dropdown, **Scan Wi-Fi**, **Test Laser**, **Laser IP**, **Port**, **Transport** (`TCP / Telnet`, `WebSocket GRBL`, `xTool HTTP`), and dynamic **Protocol / WS Path** field. |
| **Virtual COM Mode Card** | **Built-in Virtual USB COM**, **Existing COM Pair** (+ **Refresh**), **Remote USB over Wi-Fi** (+ **List USB**), driver status badge, **Driver Setup** button, **Auto-reconnect Wi-Fi**, and **Send GRBL reset (Ctrl-X) on DTR**. |
| **Bottom Action Bar** | **Connect & Create Virtual COM** (primary button), **Console** (show/hide live GRBL console), and **Info** (About & Quick Guide). |

---

## 6. Brand & Controller Setup Guides

### 6.1 Sculpfun (TS1 & Built-in Wi-Fi)
*Applies to the **Sculpfun TS1** touchscreen Wi-Fi controller as well as factory Wi-Fi models such as **SF-A9**, **iCube**, and **S30 Ultra**.*

1. Connect the TS1 / laser to your 2.4 GHz router (STA mode) or connect your PC directly to the laser's standalone hotspot (AP mode, default IP `192.168.4.1`).
2. In LightBridge, choose Brand **`Sculpfun TS1 / Wi-Fi (:8080)`** (`TCP / Telnet`, port **`8080`**, Protocol `Raw TCP`).
   - *Important:* On the Sculpfun TS1, port `81` is only for the `SCULPFUN-WEB` browser UI and does **not** accept direct GRBL commands—always use **TCP port `8080`** for live streaming (both in home Wi-Fi STA mode and AP mode `192.168.4.1:8080`).
   - *Important:* The Sculpfun TS1 only allows **one active TCP client on port `8080`** at a time. Make sure no other app or browser tab is holding a session open, and if switching between STA and AP mode, re-select the Virtual COM port in your laser software after reconnecting.
3. Click **Test Laser**, then **Connect & Create Virtual COM**.

### 6.2 MKS DLC32 / FluidNC / Grbl_ESP32 / ESP3D
*Applies to **TwoTrees (TTS / TS2)**, **Longer Ray5**, **Atomstack**, **Ortur**, **Sculpfun S30 Pro**, and custom **MKS DLC32 / FluidNC** boards.*

1. Join your board to your 2.4 GHz Wi-Fi via its WebUI or USB console.
2. In LightBridge, choose Brand **`MKS / FluidNC / ESP3D`** (`WebSocket GRBL`, port `81`, path `/`).
   - *Tip:* If your board also enables Telnet on port `23` or raw TCP on port `8080`, those work too via **`TCP / Telnet`**.
3. LightBridge automatically ignores ESP3D session metadata frames (`CURRENT_ID:`, `ACTIVE_ID:`, `PING:`) so they never interfere with GRBL streaming.

### 6.3 Ortur / Atomstack / AlgoLaser / Longer
1. Connect the laser to your 2.4 GHz Wi-Fi network and find its IP (or click **Scan Wi-Fi**).
2. Choose Brand **`Ortur / Atomstack / Longer`** (`TCP / Telnet`, port `23` or `8080`).
3. Keep Protocol on **`Auto`** (transparently passes GRBL while filtering any Telnet IAC negotiation bytes).

### 6.4 xTool Wi-Fi (D1 / D1 Pro / S1)
*Applies to xTool V1 Wi-Fi firmware exposing the local HTTP API on port `8080`.*

1. Connect your xTool laser to your Wi-Fi network (or connect to its AP at `192.168.40.1`).
2. Choose Brand **`xTool Wi-Fi (D1 / S1)`** (`xTool HTTP`, port `8080`).
3. Click **Test Laser** — LightBridge queries `/getmachinetype` and `/ping`.
4. LightBridge automatically translates GRBL commands (`?`, `$I`, `G0/G1`, `!`, `~`, `Ctrl-X`) into xTool's `/progress`, `/cmd`, and `/cnc/data` endpoints.

### 6.5 Creality Falcon & Any USB-Only Brand (Remote USB over Wi-Fi)
Stock **Creality Falcon** Wi-Fi (Falcon A1 / A1 Pro / Falcon2) uses Creality's proprietary software protocol on port `8080` rather than a raw GRBL TCP stream (LightBridge can still probe `:8080/system/getSN` and `/ws` under **`Creality Falcon (Wi-Fi WS)`**).

For **100% native USB-identical compatibility with Creality Falcon, newer xTool, or ANY USB laser**:

1. Plug your laser's USB cable into a small Linux host on your Wi-Fi (such as a **Raspberry Pi Zero 2 W**, Raspberry Pi 3/4/5, or mini-PC).
2. On the Raspberry Pi, install and start `usbipd`:
   ```bash
   sudo apt update && sudo apt install -y usbip
   sudo modprobe usbip-host
   sudo usbipd -D
   usbip list -l          # Identify your laser's busid, e.g. 1-1
   sudo usbip bind -b 1-1
   ```
3. In LightBridge:
   - Choose Brand **`Any Brand (Remote USB)`** (this selects **Remote USB over Wi-Fi** mode and port `3240`).
   - Enter the Raspberry Pi's IP address.
   - Click **List USB** to pick your laser's Bus ID (or leave blank to auto-select the first exported USB device).
   - Click **Connect & Create Virtual COM**.
4. Windows attaches the laser's **real native USB serial chip** (e.g. CH340/CP2102) over Wi-Fi — your laser software sees it identically to a direct USB cable.

*(Optional: To auto-bind on Raspberry Pi reboot, add `usbip-host` to `/etc/modules` and run `usbipd -D` + `usbip bind -b <busid>` via a small systemd service.)*

### 6.6 DIY ESP8266-01 / ESP32 Serial-to-Wi-Fi Upgrade
*Applies to any GRBL board with exposed `5V`, `GND`, `TX`, `RX` pins upgraded with an ESP8266-01 (running `ESP8266-SerialTelnet`) or ESP32.*

| Laser Motherboard | 5V→3.3V ESP-01 Breakout |
| --- | --- |
| `5V` | `VCC` |
| `GND` | `GND` |
| `TX` | `RX` |
| `RX` | `TX` |

> **Hardware Warning:** Always verify pin order on your specific board and 5V→3.3V adapter before plugging in a 4-pin cable—many boards swap `5V`/`GND` or `TX`/`RX`.

In LightBridge, pick Brand **`DIY ESP8266 / ESP32 Bridge`** (`TCP / Telnet`, port `23`, Protocol `Auto`).

### 6.7 USR-WIFI232 / HLK-RM04 Serial Modules
Choose Brand **`USR-WIFI / HLK-RM04`** (`TCP / Telnet`, port `8899`, Protocol `Raw TCP`).

---

## 7. Managing Multiple Laser Profiles

- **New:** Click **New** in the top-right corner and enter a profile name.
- **Save:** Click **Save** at any time to persist your current IP, port, brand, transport, and Virtual COM mode. If no profile exists yet, **Save** prompts you for a name and creates one.
- **Switch:** Pick any saved laser from the top-right **Laser** dropdown.
- **Remove:** Click **Remove** to delete the currently selected laser profile (you can remove all profiles to return to a blank slate).

### Where Settings Are Stored
- By default: `%APPDATA%\LightBridge\config.json`
- **Portable mode:** Create an empty file named `portable.flag` (or copy `lightbridge_config.json`) next to `LightBridge.exe` to keep all settings portable in the same folder.

---

## 8. Live GRBL Console & Diagnostics

Click **Console** at the bottom-right to expand the live console panel.
- Quick buttons:
  - **`?`** — Real-time GRBL status query (safe, zero motion).
  - **`$I`** — Firmware build & version string.
  - **`Reset`** — Sends GRBL soft-reset (`0x18` / Ctrl-X).
  - **`Clear`** — Clears console scrollback.
- You can also type any GRBL command (such as `$$` or `$#`) into the bottom input box and press **Enter**.
- **Performance Tip:** Keep the Console **hidden** during fast raster engraving jobs—LightBridge automatically skips console text formatting when collapsed so CPU usage stays near zero.

---

## 9. Command-Line (Headless CLI) Reference

LightBridge can also run headless from PowerShell, Command Prompt, or startup scripts:

```powershell
# Show all options
python run.py --help

# Scan local subnet for Wi-Fi lasers
python run.py --scan
python run.py --scan --subnet 192.168.1.0/24

# Start TCP/Telnet bridge with Built-in Virtual USB COM
python run.py --cli --host 192.168.1.50 --port 23 --transport tcp --protocol auto

# Start WebSocket GRBL bridge (MKS DLC32 / FluidNC / ESP3D)
python run.py --cli --host 192.168.1.51 --port 81 --transport websocket --ws-path /

# Start xTool HTTP bridge
python run.py --cli --host 192.168.1.52 --port 8080 --transport xtool_http

# Bridge an existing COM port pair (e.g. COM11 paired to COM10)
python run.py --cli --host 192.168.1.50 --port 23 --backend com_pair --com COM11

# Attach a Remote USB laser over Wi-Fi (Raspberry Pi usbipd)
python run.py --cli --host 192.168.1.60 --port 3240 --backend remote_usbip --busid 1-1
```

Press `Ctrl+C` in the terminal to stop and cleanly detach the virtual COM port.

---

## 10. Troubleshooting & FAQ

**`usbip-win2 Not Installed` warning**  
Install the latest `.msi` from https://github.com/vadimgrn/usbip-win2/releases, then click **Driver Setup → Re-check**.

**"Administrator permission required" when clicking Connect**  
Right-click `LightBridge.exe` and choose **Run as administrator**.

**Scan Wi-Fi doesn't find my laser**  
- Confirm your laser is powered on and joined to the **same 2.4 GHz Wi-Fi network** as your PC.
- Check if Windows Firewall or a VPN is blocking local LAN connections.
- Look up your laser's IP in your router's DHCP table (and set a **DHCP Static IP reservation** so the IP never changes!) and type it directly into **Laser IP**.

**Laser stutters or pauses during dense raster engraving**  
- Move your Wi-Fi router closer to the laser or reduce interference on the 2.4 GHz channel.
- In your desktop laser software's device settings, switch transfer mode from **Buffered** to **Synchronous** if your controller has a small serial buffer.
- Keep LightBridge's **Console** collapsed while engraving.

**Laser resets every time my software opens the COM port (or doesn't reset when expected)**  
Toggle **Send GRBL reset (Ctrl-X) on DTR** in the Virtual COM Mode card depending on what your controller expects.

**My laser software says the COM port is busy**  
Close any other software holding the port (such as vendor laser apps or serial monitors) before connecting.

---

## 11. Building From Source & Auditing the Code

Anyone can inspect every line of source code, run the full automated test suite (no laser hardware needed), and compile `dist\LightBridge.exe` themselves:

```powershell
git clone https://github.com/Dimitrios-Katsanis-luthier/LightBridge.git
cd LightBridge
pip install -r requirements.txt pyinstaller

# Run all 14 automated unit, protocol, E2E, and UI layout tests
python -m unittest discover -s tests -v

# Build standalone dist\LightBridge.exe with embedded custom icon
.\build_exe.ps1
```
