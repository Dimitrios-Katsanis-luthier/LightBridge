"""Windows driver detection, usbip-win2 attach/detach, and COM port discovery."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Set, Tuple

from .version import VIRTUAL_USB_PID, VIRTUAL_USB_VID

USBIP_WIN2_RELEASES_URL = "https://github.com/vadimgrn/usbip-win2/releases"
SERIALLOOM_RELEASES_URL = "https://github.com/RahulP5/SerialLoom/releases"


@dataclass
class ComPortInfo:
    device: str
    description: str
    vid: Optional[int] = None
    pid: Optional[int] = None

    @property
    def is_our_virtual_port(self) -> bool:
        return self.vid == VIRTUAL_USB_VID and self.pid == VIRTUAL_USB_PID

    @property
    def label(self) -> str:
        return f"{self.device} — {self.description}" if self.description else self.device


def find_usbip_exe() -> Optional[Path]:
    """Locate Microsoft-signed usbip-win2's ``usbip.exe`` if installed."""
    candidates = [
        Path(r"C:\Program Files\USBip\usbip.exe"),
        Path(r"C:\Program Files (x86)\USBip\usbip.exe"),
    ]
    prog_files = os.environ.get("ProgramFiles")
    if prog_files:
        candidates.insert(0, Path(prog_files) / "USBip" / "usbip.exe")

    for path in candidates:
        if path.is_file():
            return path

    found = shutil.which("usbip.exe") or shutil.which("usbip")
    if found:
        return Path(found)
    return None


def list_serial_ports() -> List[ComPortInfo]:
    """Enumerate available COM / serial ports via pyserial + Windows Registry fallback."""
    ports: List[ComPortInfo] = []
    seen: Set[str] = set()

    try:
        from serial.tools import list_ports  # type: ignore

        for p in list_ports.comports():
            dev = p.device
            if dev in seen:
                continue
            seen.add(dev)
            ports.append(
                ComPortInfo(
                    device=dev,
                    description=p.description or "",
                    vid=p.vid,
                    pid=p.pid,
                )
            )
    except Exception:
        pass

    # Supplement from Windows Registry in case a virtual port isn't in SetupAPI yet
    if sys.platform == "win32":
        try:
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DEVICEMAP\SERIALCOMM"
            ) as key:
                idx = 0
                while True:
                    try:
                        name, value, _ = winreg.EnumValue(key, idx)
                        idx += 1
                        if value not in seen:
                            seen.add(value)
                            ports.append(ComPortInfo(device=value, description=name))
                    except OSError:
                        break
        except OSError:
            pass

    def _sort_key(p: ComPortInfo) -> Tuple[int, str]:
        m = re.search(r"(\d+)$", p.device)
        return (int(m.group(1)) if m else 9999, p.device)

    ports.sort(key=_sort_key)
    return ports


def find_our_virtual_com_port(before_ports: Optional[Set[str]] = None) -> Optional[str]:
    """Find the COM port name assigned to our virtual CDC-ACM USB device."""
    current = list_serial_ports()
    for p in current:
        if p.is_our_virtual_port:
            return p.device
    if before_ports is not None:
        for p in current:
            if p.device not in before_ports:
                return p.device
    return None


def _run_hidden(args: List[str], timeout_s: float = 10.0) -> Tuple[int, str]:
    kwargs: dict = {
        "capture_output": True,
        "text": True,
        "timeout": timeout_s,
    }
    if sys.platform == "win32":
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        kwargs["startupinfo"] = si
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    proc = subprocess.run(args, **kwargs)
    combined = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
    return proc.returncode, combined


def attach_usbip_device(
    tcp_port: int = 3240,
    busid: str = "1-1",
    host: str = "127.0.0.1",
) -> Tuple[bool, str, Optional[int]]:
    """Attach our local virtual USB CDC-ACM device via ``usbip.exe``.

    Returns ``(ok, message, attached_port_number_or_none)``.
    """
    exe = find_usbip_exe()
    if exe is None:
        return (
            False,
            "usbip-win2 driver is not installed. Click 'Driver Setup' to install it (Microsoft-signed, Secure Boot safe).",
            None,
        )

    cmd = [str(exe)]
    if tcp_port != 3240:
        cmd.extend(["--tcp-port", str(tcp_port)])
    cmd.extend(["attach", "-r", host, "-b", busid])

    try:
        rc, out = _run_hidden(cmd, timeout_s=10.0)
    except Exception as exc:
        return False, f"Failed to run usbip.exe: {exc}", None

    if rc != 0:
        # Check if admin privileges are needed
        lower = out.lower()
        if "access" in lower or "denied" in lower or "privilege" in lower or "admin" in lower:
            return (
                False,
                "Windows requires Administrator permission to attach the virtual USB device. "
                "Please right-click LightBridge and choose 'Run as administrator'.",
                None,
            )
        return False, f"usbip.exe attach failed (exit {rc}): {out or 'No output'}", None

    # Parse exact assigned port directly from usbip.exe attach output ("attached to port 1")
    port_num: Optional[int] = None
    m_att = re.search(r"port\s+(\d+)", out, re.IGNORECASE)
    if m_att:
        port_num = int(m_att.group(1))
    if port_num is None:
        port_num = find_attached_usbip_port(exe)
    return True, out or "Attached virtual USB serial device.", port_num


def find_all_our_usbip_ports(exe: Optional[Path] = None) -> List[int]:
    """Return all currently attached usbip-win2 port numbers belonging to LightBridge."""
    exe = exe or find_usbip_exe()
    if exe is None:
        return []
    try:
        rc, out = _run_hidden([str(exe), "port"], timeout_s=5.0)
    except Exception:
        return []
    if rc != 0 or not out:
        return []

    vid_hex = f"{VIRTUAL_USB_VID:04x}"
    pid_hex = f"{VIRTUAL_USB_PID:04x}"
    matches: List[int] = []
    current_port: Optional[int] = None
    for line in out.splitlines():
        m = re.match(r"^\s*Port\s+(\d+)\s*:", line, re.IGNORECASE)
        if m:
            current_port = int(m.group(1))
            continue
        lower = line.lower()
        if current_port is not None and (
            f"{vid_hex}:{pid_hex}" in lower
            or "lightbridge" in lower
            or "127.0.0.1" in lower
        ):
            if current_port not in matches:
                matches.append(current_port)
    return matches


def detach_all_our_usbip_ports() -> int:
    """Cleanly detach any stale LightBridge virtual USB ports before re-attaching."""
    exe = find_usbip_exe()
    if exe is None:
        return 0
    ports = find_all_our_usbip_ports(exe)
    detached = 0
    for p in ports:
        try:
            rc, _ = _run_hidden([str(exe), "detach", "-p", str(p)], timeout_s=6.0)
            if rc == 0:
                detached += 1
        except Exception:
            pass
    return detached


def find_attached_usbip_port(exe: Optional[Path] = None) -> Optional[int]:
    """Parse ``usbip.exe port`` to find our attached port number for clean detach."""
    exe = exe or find_usbip_exe()
    if exe is None:
        return None
    try:
        rc, out = _run_hidden([str(exe), "port"], timeout_s=5.0)
    except Exception:
        return None
    if rc != 0 or not out:
        return None

    vid_hex = f"{VIRTUAL_USB_VID:04x}"
    pid_hex = f"{VIRTUAL_USB_PID:04x}"
    current_port: Optional[int] = None
    fallback_port: Optional[int] = None
    for line in out.splitlines():
        m = re.match(r"^\s*Port\s+(\d+)\s*:", line, re.IGNORECASE)
        if m:
            current_port = int(m.group(1))
            if fallback_port is None:
                fallback_port = current_port
        lower = line.lower()
        if current_port is not None and (
            f"{vid_hex}:{pid_hex}" in lower
            or "lightbridge" in lower
            or "127.0.0.1" in lower
        ):
            return current_port
    return fallback_port


def list_remote_usbip_devices(
    remote_host: str, tcp_port: int = 3240
) -> Tuple[bool, str, List[Tuple[str, str]]]:
    """Query a remote USB/IP host (e.g. Raspberry Pi running usbipd) for exported USB lasers.

    Returns ``(ok, message, [(busid, description), ...])``.
    """
    exe = find_usbip_exe()
    if exe is None:
        return (
            False,
            "usbip-win2 driver is not installed. Click 'Driver Setup Guide' first.",
            [],
        )
    cmd = [str(exe)]
    if tcp_port != 3240:
        cmd.extend(["--tcp-port", str(tcp_port)])
    cmd.extend(["list", "-r", remote_host.strip()])
    try:
        rc, out = _run_hidden(cmd, timeout_s=8.0)
    except Exception as exc:
        return False, f"Failed to run usbip.exe list: {exc}", []
    if rc != 0:
        return False, f"Could not list USB devices on {remote_host}: {out or f'exit {rc}'}", []

    devices: List[Tuple[str, str]] = []
    for line in out.splitlines():
        m = re.match(r"^\s*([0-9]+-[0-9.]+)\s*:\s*(.+)$", line)
        if m:
            devices.append((m.group(1).strip(), m.group(2).strip()))
    if not devices:
        return True, f"No exported USB devices found on {remote_host}.", []
    return True, f"Found {len(devices)} remote USB device(s) on {remote_host}.", devices


def detach_usbip_device(port_num: Optional[int] = None) -> Tuple[bool, str]:
    """Detach the virtual USB device cleanly via ``usbip.exe detach``."""
    exe = find_usbip_exe()
    if exe is None:
        return True, "usbip.exe not present."
    target = port_num if port_num is not None else find_attached_usbip_port(exe)
    if target is None:
        return True, "No attached virtual USB port found."
    try:
        rc, out = _run_hidden([str(exe), "detach", "-p", str(target)], timeout_s=8.0)
        return rc == 0, out
    except Exception as exc:
        return False, str(exc)


def wait_for_virtual_com(
    before_ports: Set[str],
    timeout_s: float = 8.0,
) -> Optional[str]:
    """Poll Windows COM ports until our virtual CDC-ACM COM port appears."""
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        found = find_our_virtual_com_port(before_ports)
        if found:
            return found
        time.sleep(0.2)
    return None
