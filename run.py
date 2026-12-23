"""Entry point for LightBridge (Desktop GUI or headless --cli mode)."""

from __future__ import annotations

import argparse
import signal
import sys
import time

from lightbridge.brand_presets import (
    TRANSPORT_TCP,
    TRANSPORT_WEBSOCKET,
    TRANSPORT_XTOOL_HTTP,
)
from lightbridge.com_bridge import LaserWifiBridge
from lightbridge.config import (
    BACKEND_COM_PAIR,
    BACKEND_REMOTE_USBIP,
    BACKEND_USBIP,
    LaserProfile,
    PROTOCOL_AUTO,
)
from lightbridge.network_scanner import scan_subnet
from lightbridge.version import APP_NAME, APP_TAGLINE, __version__


def _run_cli(args: argparse.Namespace) -> int:
    if args.scan:
        print(f"Scanning local Wi-Fi network ({args.subnet or 'auto /24'}) for lasers...")
        hits = scan_subnet(subnet_cidr=args.subnet)
        if not hits:
            print("No Wi-Fi laser bridge ports found.")
            return 0
        for h in hits:
            print(f"  - {h.display_label}")
        return 0

    if not args.host.strip():
        print("Error: --host <laser-ip> is required in --cli mode.", file=sys.stderr)
        return 2

    profile = LaserProfile(
        name="CLI",
        host=args.host,
        port=args.port,
        transport=args.transport,
        protocol=args.protocol,
        ws_path=args.ws_path,
        backend=args.backend,
        bridge_com_port=args.com or "",
        remote_usbip_busid=args.busid or "",
        baudrate=args.baud,
        usbip_tcp_port=args.usbip_port,
        reset_on_dtr=args.reset_on_dtr,
    )
    bridge = LaserWifiBridge(
        profile=profile,
        on_log=lambda lvl, msg: print(f"[{time.strftime('%H:%M:%S')}] [{lvl}] {msg}", flush=True),
    )

    stop = False

    def _handle_sig(_sig, _frame) -> None:
        nonlocal stop
        stop = True

    signal.signal(signal.SIGINT, _handle_sig)
    signal.signal(signal.SIGTERM, _handle_sig)

    ok, msg = bridge.start()
    print(msg, flush=True)
    if not ok:
        return 1

    print("Press Ctrl+C to stop and remove the virtual COM port.", flush=True)
    try:
        while not stop:
            time.sleep(0.5)
    finally:
        bridge.stop()
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="LightBridge",
        description=f"{APP_NAME} v{__version__} — {APP_TAGLINE}",
    )
    parser.add_argument("--cli", action="store_true", help="Run headless in terminal (no GUI)")
    parser.add_argument("--scan", action="store_true", help="Scan Wi-Fi subnet for lasers (CLI)")
    parser.add_argument("--subnet", default=None, help="Subnet CIDR to scan (e.g. 192.168.1.0/24)")
    parser.add_argument("--host", default="", help="Laser Wi-Fi IP address")
    parser.add_argument("--port", type=int, default=23, help="Laser network port (default: 23)")
    parser.add_argument(
        "--transport",
        choices=[TRANSPORT_TCP, TRANSPORT_WEBSOCKET, TRANSPORT_XTOOL_HTTP],
        default=TRANSPORT_TCP,
        help="Laser network transport",
    )
    parser.add_argument(
        "--protocol",
        choices=["auto", "raw", "telnet"],
        default=PROTOCOL_AUTO,
        help="TCP protocol filter mode (for --transport tcp)",
    )
    parser.add_argument("--ws-path", default="/", help="WebSocket URL path (e.g. / or /ws)")
    parser.add_argument(
        "--backend",
        choices=[BACKEND_USBIP, BACKEND_COM_PAIR, BACKEND_REMOTE_USBIP],
        default=BACKEND_USBIP,
        help="Virtual COM backend",
    )
    parser.add_argument("--com", default="", help="Local COM port (for --backend com_pair)")
    parser.add_argument("--busid", default="", help="Remote USB Bus ID (for --backend remote_usbip)")
    parser.add_argument("--baud", type=int, default=115200, help="Baud rate (for com_pair mode)")
    parser.add_argument("--usbip-port", type=int, default=3240, help="Local USB/IP TCP port")
    parser.add_argument(
        "--reset-on-dtr", action="store_true", help="Send GRBL soft-reset (0x18) on DTR"
    )

    args = parser.parse_args()
    if args.cli or args.scan:
        return _run_cli(args)

    from lightbridge.gui import launch_gui

    launch_gui()
    return 0


if __name__ == "__main__":
    sys.exit(main())
