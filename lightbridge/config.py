"""Persistent JSON configuration and multi-brand laser profile management."""

from __future__ import annotations

import json
import os
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import List, Optional

from .brand_presets import TRANSPORT_TCP, TRANSPORT_WEBSOCKET, TRANSPORT_XTOOL_HTTP

PROTOCOL_AUTO = "auto"
PROTOCOL_RAW = "raw"
PROTOCOL_TELNET = "telnet"

BACKEND_USBIP = "usbip"
BACKEND_COM_PAIR = "com_pair"
BACKEND_REMOTE_USBIP = "remote_usbip"


@dataclass
class LaserProfile:
    """Configuration for a single saved Wi-Fi enabled laser machine."""

    name: str = ""
    brand_preset: str = ""
    host: str = ""
    port: int = 23
    transport: str = TRANSPORT_TCP  # "tcp", "websocket", "xtool_http"
    protocol: str = PROTOCOL_AUTO  # "auto", "raw", "telnet" (TCP only)
    ws_path: str = "/"  # WebSocket endpoint path ("/" or "/ws")
    backend: str = BACKEND_USBIP  # "usbip", "com_pair", "remote_usbip"
    bridge_com_port: str = ""  # Local COM port in "com_pair" mode
    remote_usbip_busid: str = ""  # Remote USB Bus ID in "remote_usbip" mode
    baudrate: int = 115200
    usbip_tcp_port: int = 3240
    auto_reconnect: bool = True
    reset_on_dtr: bool = False  # Optional: send GRBL soft-reset (0x18) on DTR
    sync_frame_loops: bool = True  # Wait for laser Idle between frame passes (prevents extra loops)
    connect_timeout_s: float = 4.0

    @classmethod
    def from_dict(cls, data: dict) -> "LaserProfile":
        valid = {k: v for k, v in data.items() if k in cls.__dataclass_fields__}
        profile = cls(**valid)
        profile.port = max(1, min(65535, int(profile.port)))
        profile.usbip_tcp_port = max(1024, min(65535, int(profile.usbip_tcp_port)))
        profile.baudrate = max(1200, int(profile.baudrate))
        if profile.transport not in (TRANSPORT_TCP, TRANSPORT_WEBSOCKET, TRANSPORT_XTOOL_HTTP):
            profile.transport = TRANSPORT_TCP
        if profile.protocol not in (PROTOCOL_AUTO, PROTOCOL_RAW, PROTOCOL_TELNET):
            profile.protocol = PROTOCOL_AUTO
        if profile.backend not in (BACKEND_USBIP, BACKEND_COM_PAIR, BACKEND_REMOTE_USBIP):
            profile.backend = BACKEND_USBIP
        if not profile.ws_path.startswith("/"):
            profile.ws_path = "/" + profile.ws_path
        return profile


@dataclass
class AppConfig:
    """Top-level saved application configuration (starts empty until user adds a laser)."""

    profiles: List[LaserProfile] = field(default_factory=list)
    active_profile_index: int = -1
    show_console: bool = False
    auto_start_bridge: bool = False

    def active_profile(self) -> Optional[LaserProfile]:
        if not self.profiles:
            self.active_profile_index = -1
            return None
        if self.active_profile_index < 0 or self.active_profile_index >= len(self.profiles):
            self.active_profile_index = 0
        return self.profiles[self.active_profile_index]


def get_config_path() -> Path:
    """Return config file path (portable if next to executable, else APPDATA)."""
    if getattr(sys, "frozen", False):
        app_dir = Path(sys.executable).resolve().parent
    else:
        app_dir = Path(__file__).resolve().parent.parent

    portable = app_dir / "lightbridge_config.json"
    if portable.exists() or (app_dir / "portable.flag").exists():
        return portable

    appdata = os.environ.get("APPDATA")
    if appdata:
        base = Path(appdata) / "LightBridge"
    else:
        base = Path.home() / ".config" / "lightbridge"
    return base / "config.json"


def load_config(path: Optional[Path] = None) -> AppConfig:
    """Load saved configuration from disk; returns an empty global slate if none exists."""
    cfg_path = path or get_config_path()
    if not cfg_path.exists():
        return AppConfig()
    try:
        raw = json.loads(cfg_path.read_text(encoding="utf-8"))
        profiles_raw = raw.get("profiles") or []
        profiles = [LaserProfile.from_dict(p) for p in profiles_raw if isinstance(p, dict)]
        idx = int(raw.get("active_profile_index", 0 if profiles else -1))
        if not profiles:
            idx = -1
        else:
            idx = max(0, min(idx, len(profiles) - 1))
        return AppConfig(
            profiles=profiles,
            active_profile_index=idx,
            show_console=bool(raw.get("show_console", False)),
            auto_start_bridge=bool(raw.get("auto_start_bridge", False)),
        )
    except Exception:
        return AppConfig()


def save_config(cfg: AppConfig, path: Optional[Path] = None) -> Path:
    """Atomically write configuration to disk."""
    cfg_path = path or get_config_path()
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "profiles": [asdict(p) for p in cfg.profiles],
        "active_profile_index": cfg.active_profile_index,
        "show_console": cfg.show_console,
        "auto_start_bridge": cfg.auto_start_bridge,
    }
    tmp_path = cfg_path.with_suffix(".tmp")
    tmp_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    tmp_path.replace(cfg_path)
    return cfg_path
