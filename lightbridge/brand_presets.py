"""Global brand/controller presets and quick-port definitions."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Tuple


TRANSPORT_TCP = "tcp"
TRANSPORT_WEBSOCKET = "websocket"
TRANSPORT_XTOOL_HTTP = "xtool_http"

BRAND_PLACEHOLDER = "Select brand..."
QUICK_PORT_PLACEHOLDER = "Select port..."


@dataclass(frozen=True)
class BrandPreset:
    key: str
    label: str
    transport: str
    port: int
    protocol: str = "auto"  # "auto", "raw", "telnet" (TCP)
    ws_path: str = "/"  # WebSocket path
    backend: str = "usbip"  # "usbip", "com_pair", "remote_usbip"
    notes: str = ""


BRAND_PRESETS: List[BrandPreset] = [
    BrandPreset(
        key="sculpfun_ts1",
        label="Sculpfun TS1 / Wi-Fi (:8080)",
        transport=TRANSPORT_TCP,
        port=8080,
        protocol="raw",
        notes="Sculpfun TS1 & built-in Wi-Fi (STA router IP or AP 192.168.4.1) — Raw TCP port 8080. Only 1 client at a time.",
    ),
    BrandPreset(
        key="sculpfun_wifi",
        label="Sculpfun (TCP :23)",
        transport=TRANSPORT_TCP,
        port=23,
        protocol="auto",
        notes="Sculpfun models using Telnet/TCP port 23 (or try 8080 / 8847 in Quick Port).",
    ),
    BrandPreset(
        key="ortur_atomstack_longer",
        label="Ortur / Atomstack / Longer",
        transport=TRANSPORT_TCP,
        port=23,
        protocol="auto",
        notes="Standard GRBL Ethernet/Telnet serial bridge on port 23 (or 8080).",
    ),
    BrandPreset(
        key="mks_fluidnc_ws",
        label="MKS / FluidNC / ESP3D",
        transport=TRANSPORT_WEBSOCKET,
        port=81,
        ws_path="/",
        notes="WebSocket port 81 — MKS DLC32, FluidNC, Grbl_ESP32, TwoTrees, Longer Ray5, ESP3D-WebUI.",
    ),
    BrandPreset(
        key="creality_falcon_ws",
        label="Creality Falcon (Wi-Fi WS)",
        transport=TRANSPORT_WEBSOCKET,
        port=8080,
        ws_path="/ws",
        notes="Probes :8080/system/getSN & /ws. For stock locked firmware, use 'Any Brand (Remote USB)'.",
    ),
    BrandPreset(
        key="xtool_wifi",
        label="xTool Wi-Fi (D1 / S1)",
        transport=TRANSPORT_XTOOL_HTTP,
        port=8080,
        notes="Translates GRBL serial commands to xTool's local HTTP API on port 8080.",
    ),
    BrandPreset(
        key="diy_esp_bridge",
        label="DIY ESP8266 / ESP32 Bridge",
        transport=TRANSPORT_TCP,
        port=23,
        protocol="auto",
        notes="Custom UART-to-WiFi mod (ESP8266-SerialTelnet, esp-link, or custom ESP32 TCP bridge).",
    ),
    BrandPreset(
        key="usr_wifi_8899",
        label="USR-WIFI / HLK-RM04",
        transport=TRANSPORT_TCP,
        port=8899,
        protocol="raw",
        notes="Transparent UART-to-WiFi industrial serial module on raw TCP port 8899.",
    ),
    BrandPreset(
        key="universal_remote_usb",
        label="Any Brand (Remote USB)",
        transport=TRANSPORT_TCP,
        port=3240,
        backend="remote_usbip",
        notes="Native USB over Wi-Fi via a Raspberry Pi / usbipd host — works with Creality Falcon & all USB lasers.",
    ),
]

# Compact quick-port presets: (display_label, port, transport, ws_path, protocol)
QUICK_PORTS: List[Tuple[str, int, str, str, str]] = [
    ("8080 · Sculpfun TS1 / GRBL", 8080, TRANSPORT_TCP, "/", "raw"),
    ("23 · GRBL / Telnet", 23, TRANSPORT_TCP, "/", "auto"),
    ("81 · FluidNC / MKS WS", 81, TRANSPORT_WEBSOCKET, "/", "auto"),
    ("8080 · xTool HTTP", 8080, TRANSPORT_XTOOL_HTTP, "/", "auto"),
    ("8080 · Creality /ws", 8080, TRANSPORT_WEBSOCKET, "/ws", "auto"),
    ("8847 · ESP32 GRBL TCP", 8847, TRANSPORT_TCP, "/", "auto"),
    ("8899 · USR-WIFI Raw", 8899, TRANSPORT_TCP, "/", "raw"),
    ("3240 · Remote USB/IP", 3240, TRANSPORT_TCP, "/", "auto"),
]

PRESET_BY_KEY: Dict[str, BrandPreset] = {p.key: p for p in BRAND_PRESETS}
PRESET_BY_LABEL: Dict[str, BrandPreset] = {p.label: p for p in BRAND_PRESETS}
