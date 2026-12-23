"""Application metadata and frozen/source asset path resolution."""

from __future__ import annotations

import sys
from pathlib import Path

APP_NAME = "LightBridge"
APP_TAGLINE = "Open-source Wi-Fi to Virtual COM bridge for laser engravers"
APP_REPO_URL = "https://github.com/Dimitrios-Katsanis-luthier/LightBridge"
__version__ = "2.0.3"

# Open-source pid.codes-style VID/PID for our virtual CDC-ACM USB Serial device.
# Windows 10/11 loads the inbox Microsoft usbser.sys driver automatically via
# USB CDC-ACM class codes (bDeviceClass=0x02, Interface 0x02/0x02/0x01).
VIRTUAL_USB_VID = 0x1209
VIRTUAL_USB_PID = 0x4C42
VIRTUAL_USB_MANUFACTURER = "LightBridge"
VIRTUAL_USB_PRODUCT = "LightBridge Virtual COM"
VIRTUAL_USB_SERIAL = "LBRIDGE-0001"


def get_asset_path(filename: str) -> Path:
    """Resolve an asset file both when running from source and inside a PyInstaller .exe."""
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        return Path(meipass) / "assets" / filename
    return Path(__file__).resolve().parent.parent / "assets" / filename
