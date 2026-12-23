"""Clean, minimal, modern Windows-native UI for LightBridge."""

from __future__ import annotations

import ctypes
import queue
import sys
import threading
import time
import tkinter as tk
from tkinter import messagebox, simpledialog, ttk
import webbrowser
from typing import List, Optional, Tuple

from .brand_presets import (
    BRAND_PLACEHOLDER,
    BRAND_PRESETS,
    PRESET_BY_KEY,
    PRESET_BY_LABEL,
    QUICK_PORT_PLACEHOLDER,
    QUICK_PORTS,
    TRANSPORT_TCP,
    TRANSPORT_WEBSOCKET,
    TRANSPORT_XTOOL_HTTP,
)
from .com_bridge import BridgeSnapshot, LaserWifiBridge
from .config import (
    AppConfig,
    BACKEND_COM_PAIR,
    BACKEND_REMOTE_USBIP,
    BACKEND_USBIP,
    LaserProfile,
    PROTOCOL_AUTO,
    PROTOCOL_RAW,
    PROTOCOL_TELNET,
    load_config,
    save_config,
)
from .driver_manager import (
    SERIALLOOM_RELEASES_URL,
    USBIP_WIN2_RELEASES_URL,
    find_usbip_exe,
    list_remote_usbip_devices,
    list_serial_ports,
)
from .network_scanner import (
    DiscoveredLaser,
    default_subnet_cidr,
    probe_creality_falcon,
    scan_subnet,
)
from .tcp_client import test_grbl_connection
from .version import APP_NAME, APP_REPO_URL, APP_TAGLINE, __version__, get_asset_path
from .ws_client import test_websocket_connection
from .xtool_client import test_xtool_connection


# Clean modern light-neutral industrial palette (Braun / Fluent / Precision Tool)
BG_WINDOW = "#F4F5F7"
BG_SURFACE = "#FFFFFF"
BG_SUBTLE = "#ECEEF2"
BG_INPUT = "#FFFFFF"
BG_CONSOLE = "#16181D"
BORDER = "#D8DCE3"
BORDER_FOCUS = "#9CA3AF"

INK_PRIMARY = "#181B20"
INK_SECONDARY = "#555D6B"
INK_MUTED = "#7C8594"

ACCENT_PRIMARY = "#D9480F"  # Precision laser vermilion/orange
ACCENT_PRIMARY_HOVER = "#B83B0B"
ACCENT_STOP = "#C92A2A"
ACCENT_STOP_HOVER = "#A61E1E"
ACCENT_OK = "#15803D"
ACCENT_WARN = "#B45309"
ACCENT_DANGER = "#C92A2A"
BTN_BG = "#E6EBF2"
BTN_HOVER = "#D6DFEB"
BTN_ACTIVE = "#C6D3E3"
BTN_BORDER = "#A8B5C7"
BTN_DISABLED_BG = "#F3F4F6"
BTN_DISABLED_BORDER = "#DFE3E8"

FONT_FAMILY = "Segoe UI"
FONT_MONO = "Consolas"


NO_LASER_PLACEHOLDER = "No saved laser"


def _apply_window_icon(win: tk.Misc) -> None:
    """Apply the custom LightBridge .ico / .png icon cleanly on Windows and other platforms."""
    try:
        ico = get_asset_path("lightbridge.ico")
        if sys.platform == "win32" and ico.is_file():
            win.iconbitmap(default=str(ico))  # type: ignore[attr-defined]
            return
    except Exception:
        pass
    try:
        png = get_asset_path("lightbridge.png")
        if png.is_file():
            img = tk.PhotoImage(file=str(png))
            win._icon_img = img  # type: ignore[attr-defined]
            win.iconphoto(True, img)  # type: ignore[attr-defined]
    except Exception:
        pass


def _enable_dpi_awareness() -> None:
    if sys.platform == "win32":
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            try:
                ctypes.windll.user32.SetProcessDPIAware()
            except Exception:
                pass


def _fmt_bytes(num: int) -> str:
    if num < 1024:
        return f"{num} B"
    if num < 1024 * 1024:
        return f"{num / 1024:.1f} KB"
    return f"{num / (1024 * 1024):.2f} MB"


def _fmt_rate(bps: float) -> str:
    if bps < 1024:
        return f"{bps:.0f} B/s"
    return f"{bps / 1024:.1f} KB/s"


def _make_button(
    parent,
    text: str,
    command,
    *,
    variant: str = "secondary",
    padx: int = 12,
    pady: int = 5,
    font_size: int = 9,
    bold: bool = False,
) -> tk.Button:
    """Create a crisp, clearly tactile button with hover and disabled styling."""
    if variant == "primary":
        bg, hover, active, fg, border_c = (
            ACCENT_PRIMARY,
            ACCENT_PRIMARY_HOVER,
            "#9A3108",
            "#FFFFFF",
            ACCENT_PRIMARY,
        )
    elif variant == "danger":
        bg, hover, active, fg, border_c = (
            "#FDF2F2",
            "#FDE2E2",
            "#FACACA",
            ACCENT_DANGER,
            "#E8B4B4",
        )
    elif variant == "stop":
        bg, hover, active, fg, border_c = (
            ACCENT_STOP,
            ACCENT_STOP_HOVER,
            "#8C1919",
            "#FFFFFF",
            ACCENT_STOP,
        )
    else:
        bg, hover, active, fg, border_c = (
            BTN_BG,
            BTN_HOVER,
            BTN_ACTIVE,
            INK_PRIMARY,
            BTN_BORDER,
        )

    weight = "bold" if (bold or variant in ("primary", "stop")) else "normal"
    btn = tk.Button(
        parent,
        text=text,
        command=command,
        bg=bg,
        fg=fg,
        activebackground=active,
        activeforeground=fg,
        disabledforeground="#9CA3AF",
        relief="flat",
        bd=0,
        highlightthickness=1,
        highlightbackground=border_c,
        highlightcolor=BORDER_FOCUS,
        padx=padx,
        pady=pady,
        cursor="hand2",
        font=(FONT_FAMILY, font_size, weight),
    )
    btn._base_bg = bg  # type: ignore[attr-defined]
    btn._hover_bg = hover  # type: ignore[attr-defined]
    btn._base_border = border_c  # type: ignore[attr-defined]

    def _on_enter(_e) -> None:
        if str(btn.cget("state")) != "disabled":
            btn.configure(bg=btn._hover_bg)  # type: ignore[attr-defined]

    def _on_leave(_e) -> None:
        if str(btn.cget("state")) != "disabled":
            btn.configure(bg=btn._base_bg)  # type: ignore[attr-defined]

    btn.bind("<Enter>", _on_enter)
    btn.bind("<Leave>", _on_leave)
    return btn


def _set_button_enabled(btn: tk.Button, enabled: bool) -> None:
    """Visually distinguish enabled vs disabled tactile buttons."""
    if enabled:
        btn.configure(
            state="normal",
            bg=getattr(btn, "_base_bg", BTN_BG),
            highlightbackground=getattr(btn, "_base_border", BTN_BORDER),
            cursor="hand2",
        )
    else:
        btn.configure(
            state="disabled",
            bg=BTN_DISABLED_BG,
            highlightbackground=BTN_DISABLED_BORDER,
            cursor="arrow",
        )


def _set_button_style(btn: tk.Button, variant: str) -> None:
    if variant == "primary":
        bg, hover, active, fg, border_c = (
            ACCENT_PRIMARY,
            ACCENT_PRIMARY_HOVER,
            "#9A3108",
            "#FFFFFF",
            ACCENT_PRIMARY,
        )
    elif variant == "stop":
        bg, hover, active, fg, border_c = (
            ACCENT_STOP,
            ACCENT_STOP_HOVER,
            "#8C1919",
            "#FFFFFF",
            ACCENT_STOP,
        )
    else:
        bg, hover, active, fg, border_c = (
            BTN_BG,
            BTN_HOVER,
            BTN_ACTIVE,
            INK_PRIMARY,
            BTN_BORDER,
        )
    btn._base_bg = bg  # type: ignore[attr-defined]
    btn._hover_bg = hover  # type: ignore[attr-defined]
    btn._base_border = border_c  # type: ignore[attr-defined]
    btn.configure(
        bg=bg,
        fg=fg,
        activebackground=active,
        activeforeground=fg,
        highlightbackground=border_c,
    )


class StatusDot(tk.Canvas):
    """Crisp anti-aliased-looking status circle (avoids Unicode font misalignment)."""

    def __init__(self, parent, size: int = 10, color: str = INK_MUTED, bg: str = BG_SURFACE) -> None:
        super().__init__(
            parent, width=size, height=size, bg=bg, highlightthickness=0, bd=0
        )
        self._oval = self.create_oval(1, 1, size - 1, size - 1, fill=color, outline="")

    def set_color(self, color: str) -> None:
        self.itemconfigure(self._oval, fill=color)


class ScannerDialog(tk.Toplevel):
    """Clean modal LAN scanner dialog to discover Wi-Fi lasers across brands."""

    def __init__(self, parent: tk.Tk, on_select) -> None:
        super().__init__(parent)
        self.title("Scan Wi-Fi Network")
        self.configure(bg=BG_WINDOW)
        self.geometry("620x400")
        self.minsize(520, 340)
        self.transient(parent)
        self.grab_set()
        _apply_window_icon(self)

        self._on_select = on_select
        self._cancel = threading.Event()
        self._results: List[DiscoveredLaser] = []

        self._build_ui()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self._start_scan()

    def _build_ui(self) -> None:
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)

        top = tk.Frame(self, bg=BG_WINDOW, padx=16, pady=12)
        top.grid(row=0, column=0, sticky="ew")
        top.columnconfigure(3, weight=1)

        tk.Label(top, text="Subnet", bg=BG_WINDOW, fg=INK_SECONDARY, font=(FONT_FAMILY, 9)).grid(
            row=0, column=0, sticky="w"
        )
        self.subnet_var = tk.StringVar(value=default_subnet_cidr())
        tk.Entry(
            top,
            textvariable=self.subnet_var,
            bg=BG_INPUT,
            fg=INK_PRIMARY,
            relief="flat",
            highlightthickness=1,
            highlightbackground=BORDER,
            highlightcolor=ACCENT_PRIMARY,
            font=(FONT_MONO, 10),
            width=18,
        ).grid(row=0, column=1, padx=(8, 8), ipady=4)

        self.scan_btn = _make_button(top, "Rescan", self._start_scan, padx=12, pady=4)
        self.scan_btn.grid(row=0, column=2)

        self.status_var = tk.StringVar(value="Scanning ports 23, 81, 8080, 8899, 2323...")
        tk.Label(
            top, textvariable=self.status_var, bg=BG_WINDOW, fg=INK_SECONDARY, font=(FONT_FAMILY, 9)
        ).grid(row=0, column=3, sticky="e", padx=(12, 0))

        box = tk.Frame(
            self, bg=BG_SURFACE, highlightthickness=1, highlightbackground=BORDER, padx=4, pady=4
        )
        box.grid(row=1, column=0, sticky="nsew", padx=16, pady=(0, 12))
        box.columnconfigure(0, weight=1)
        box.rowconfigure(0, weight=1)

        self.listbox = tk.Listbox(
            box,
            bg=BG_SURFACE,
            fg=INK_PRIMARY,
            selectbackground="#FDE8DC",
            selectforeground=INK_PRIMARY,
            borderwidth=0,
            highlightthickness=0,
            font=(FONT_MONO, 9),
        )
        self.listbox.grid(row=0, column=0, sticky="nsew", padx=4, pady=4)
        self.listbox.bind("<Double-Button-1>", lambda _e: self._choose_selected())

        sb = ttk.Scrollbar(box, orient="vertical", command=self.listbox.yview)
        sb.grid(row=0, column=1, sticky="ns")
        self.listbox.configure(yscrollcommand=sb.set)

        bottom = tk.Frame(self, bg=BG_WINDOW, padx=16, pady=12)
        bottom.grid(row=2, column=0, sticky="ew")
        bottom.columnconfigure(0, weight=1)

        tk.Label(
            bottom,
            text="Double-click a device to fill its IP, port, and protocol.",
            bg=BG_WINDOW,
            fg=INK_MUTED,
            font=(FONT_FAMILY, 8),
        ).grid(row=0, column=0, sticky="w")

        _make_button(bottom, "Cancel", self._on_close, padx=14, pady=5).grid(
            row=0, column=1, padx=(8, 6)
        )
        _make_button(
            bottom, "Use Selected", self._choose_selected, variant="primary", padx=14, pady=5
        ).grid(row=0, column=2)

    def _start_scan(self) -> None:
        self._cancel.set()
        self._cancel = threading.Event()
        self._results = []
        self.listbox.delete(0, "end")
        self.listbox.insert("end", " Scanning local Wi-Fi network...")
        self.scan_btn.configure(state="disabled")
        cidr = self.subnet_var.get().strip()
        cancel_ev = self._cancel

        def _worker() -> None:
            try:
                hits = scan_subnet(
                    subnet_cidr=cidr,
                    progress_cb=lambda done, total: self.after(
                        0,
                        lambda d=done, t=total: self.status_var.set(
                            f"Scanning {int(d * 100 / max(1, t))}%"
                        ),
                    ),
                    cancel_check=cancel_ev.is_set,
                )
            except Exception as exc:
                self.after(0, lambda: self._finish_scan([], f"Invalid subnet: {exc}"))
                return
            if not cancel_ev.is_set():
                self.after(0, lambda: self._finish_scan(hits, None))

        threading.Thread(target=_worker, daemon=True).start()

    def _finish_scan(self, hits: List[DiscoveredLaser], err: Optional[str]) -> None:
        if not self.winfo_exists():
            return
        self.scan_btn.configure(state="normal")
        self.listbox.delete(0, "end")
        self._results = hits
        if err:
            self.status_var.set(err)
            self.listbox.insert("end", f" Error: {err}")
            return
        if not hits:
            self.status_var.set("No devices found")
            self.listbox.insert(
                "end",
                " No laser ports responded. Check power/Wi-Fi or enter the IP manually.",
            )
            return
        self.status_var.set(f"Found {len(hits)} device(s)")
        for hit in hits:
            self.listbox.insert("end", f" {hit.display_label}")
        self.listbox.selection_set(0)

    def _choose_selected(self) -> None:
        sel = self.listbox.curselection()
        if not sel or not self._results or sel[0] >= len(self._results):
            return
        chosen = self._results[sel[0]]
        self._on_select(chosen)
        self._on_close()

    def _on_close(self) -> None:
        self._cancel.set()
        self.destroy()


class DriverSetupDialog(tk.Toplevel):
    """Minimal setup guide for the Microsoft-signed usbip-win2 driver."""

    def __init__(self, parent: tk.Tk, on_recheck) -> None:
        super().__init__(parent)
        self.title("Driver Setup")
        self.configure(bg=BG_WINDOW)
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()
        _apply_window_icon(self)
        self._on_recheck = on_recheck
        self._build_ui()
        self.update_idletasks()
        w = max(540, self.winfo_reqwidth())
        h = self.winfo_reqheight()
        self.geometry(f"{w}x{h}")

    def _build_ui(self) -> None:
        pad = tk.Frame(self, bg=BG_WINDOW, padx=20, pady=18)
        pad.pack(fill="both", expand=True)

        tk.Label(
            pad,
            text="Virtual COM Driver Setup",
            bg=BG_WINDOW,
            fg=INK_PRIMARY,
            font=(FONT_FAMILY, 12, "bold"),
            anchor="w",
        ).pack(fill="x")

        tk.Label(
            pad,
            text=(
                "Windows requires a Microsoft-signed driver to expose a COM port. "
                "Instead of closed-source tools or disabling Secure Boot, this app uses "
                "open-source usbip-win2 together with Windows' built-in usbser.sys driver."
            ),
            bg=BG_WINDOW,
            fg=INK_SECONDARY,
            font=(FONT_FAMILY, 9),
            justify="left",
            wraplength=500,
            anchor="w",
        ).pack(fill="x", pady=(6, 12))

        card = tk.Frame(
            pad, bg=BG_SURFACE, padx=14, pady=12, highlightthickness=1, highlightbackground=BORDER
        )
        card.pack(fill="x", pady=(0, 10))

        tk.Label(
            card,
            text="1. Install usbip-win2 (Recommended, Secure Boot safe)",
            bg=BG_SURFACE,
            fg=INK_PRIMARY,
            font=(FONT_FAMILY, 9, "bold"),
            anchor="w",
        ).pack(fill="x")

        tk.Label(
            card,
            text="Download and run the latest .msi from GitHub, then click Re-check.",
            bg=BG_SURFACE,
            fg=INK_SECONDARY,
            font=(FONT_FAMILY, 9),
            anchor="w",
        ).pack(fill="x", pady=(4, 10))

        row = tk.Frame(card, bg=BG_SURFACE)
        row.pack(fill="x")
        _make_button(
            row,
            "Open usbip-win2 Releases",
            lambda: webbrowser.open(USBIP_WIN2_RELEASES_URL),
            variant="primary",
            padx=12,
            pady=5,
        ).pack(side="left")
        _make_button(row, "Re-check", self._recheck, padx=12, pady=5).pack(side="left", padx=(8, 0))

        self.driver_msg = tk.StringVar()
        self.driver_lbl = tk.Label(
            card,
            textvariable=self.driver_msg,
            bg=BG_SURFACE,
            fg=ACCENT_WARN,
            font=(FONT_FAMILY, 9, "bold"),
            anchor="w",
        )
        self.driver_lbl.pack(fill="x", pady=(8, 0))
        self._update_status_text()

        alt = tk.Frame(
            pad, bg=BG_SURFACE, padx=14, pady=12, highlightthickness=1, highlightbackground=BORDER
        )
        alt.pack(fill="x")

        tk.Label(
            alt,
            text="2. Alternative: Use Existing COM Pair (SerialLoom / com0com)",
            bg=BG_SURFACE,
            fg=INK_PRIMARY,
            font=(FONT_FAMILY, 9, "bold"),
            anchor="w",
        ).pack(fill="x")

        tk.Label(
            alt,
            text="Select 'Existing COM Pair' in the main window if you already have a paired COM port.",
            bg=BG_SURFACE,
            fg=INK_SECONDARY,
            font=(FONT_FAMILY, 9),
            wraplength=480,
            justify="left",
            anchor="w",
        ).pack(fill="x", pady=(4, 8))

        _make_button(
            alt,
            "Open SerialLoom Releases",
            lambda: webbrowser.open(SERIALLOOM_RELEASES_URL),
            padx=10,
            pady=4,
        ).pack(anchor="w")

        foot = tk.Frame(pad, bg=BG_WINDOW)
        foot.pack(fill="x", pady=(12, 0))
        _make_button(foot, "Close", self.destroy, padx=16, pady=5).pack(side="right")

    def _update_status_text(self) -> None:
        exe = find_usbip_exe()
        if exe:
            self.driver_msg.set(f"Ready: {exe}")
            self.driver_lbl.configure(fg=ACCENT_OK)
        else:
            self.driver_msg.set("Not detected yet.")
            self.driver_lbl.configure(fg=ACCENT_WARN)

    def _recheck(self) -> None:
        self._update_status_text()
        if self._on_recheck:
            self._on_recheck()


class InfoDialog(tk.Toplevel):
    """Clean About & Quick-Start Info dialog with embedded LightBridge emblem."""

    def __init__(self, parent: tk.Tk, on_open_driver_setup) -> None:
        super().__init__(parent)
        self.title(f"About {APP_NAME}")
        self.configure(bg=BG_WINDOW)
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()
        _apply_window_icon(self)
        self._on_open_driver_setup = on_open_driver_setup
        self._emblem_img: Optional[tk.PhotoImage] = None
        self._build_ui()
        self.update_idletasks()
        w = max(500, self.winfo_reqwidth() + 8)
        h = self.winfo_reqheight() + 8
        self.geometry(f"{w}x{h}")

    def _build_ui(self) -> None:
        pad = tk.Frame(self, bg=BG_WINDOW, padx=20, pady=18)
        pad.pack(fill="both", expand=True)

        # Header with custom 64x64 emblem
        hdr = tk.Frame(pad, bg=BG_WINDOW)
        hdr.pack(fill="x", pady=(0, 14))

        png = get_asset_path("lightbridge.png")
        if png.is_file():
            try:
                self._emblem_img = tk.PhotoImage(file=str(png)).subsample(4, 4)
                tk.Label(hdr, image=self._emblem_img, bg=BG_WINDOW).pack(
                    side="left", padx=(0, 14)
                )
            except Exception:
                pass

        title_col = tk.Frame(hdr, bg=BG_WINDOW)
        title_col.pack(side="left", fill="x", expand=True)
        tk.Label(
            title_col,
            text=f"{APP_NAME}  v{__version__}",
            bg=BG_WINDOW,
            fg=INK_PRIMARY,
            font=(FONT_FAMILY, 13, "bold"),
            anchor="w",
        ).pack(fill="x")
        tk.Label(
            title_col,
            text=APP_TAGLINE,
            bg=BG_WINDOW,
            fg=INK_SECONDARY,
            font=(FONT_FAMILY, 9),
            anchor="w",
        ).pack(fill="x", pady=(2, 0))
        tk.Label(
            title_col,
            text="MIT Open-Source License  •  Zero telemetry  •  Windows 10/11 Secure Boot safe",
            bg=BG_WINDOW,
            fg=INK_MUTED,
            font=(FONT_FAMILY, 8),
            anchor="w",
        ).pack(fill="x", pady=(4, 0))

        # Quick 3-step guide card
        guide = tk.Frame(
            pad, bg=BG_SURFACE, padx=14, pady=12, highlightthickness=1, highlightbackground=BORDER
        )
        guide.pack(fill="x", pady=(0, 10))
        tk.Label(
            guide,
            text="How to Connect",
            bg=BG_SURFACE,
            fg=INK_PRIMARY,
            font=(FONT_FAMILY, 9, "bold"),
            anchor="w",
        ).pack(fill="x")
        tk.Label(
            guide,
            text=(
                "1. Pick your Brand / Quick Port or click Scan Wi-Fi to detect your laser.\n"
                "2. Click Connect & Create Virtual COM (uses Microsoft-signed usbip-win2 + inbox usbser.sys).\n"
                "3. Select the new COMx port inside your GRBL laser software just like a USB cable."
            ),
            bg=BG_SURFACE,
            fg=INK_SECONDARY,
            font=(FONT_FAMILY, 9),
            justify="left",
            wraplength=440,
            anchor="w",
        ).pack(fill="x", pady=(6, 0))

        # Supported transports card
        transports = tk.Frame(
            pad, bg=BG_SURFACE, padx=14, pady=10, highlightthickness=1, highlightbackground=BORDER
        )
        transports.pack(fill="x", pady=(0, 12))
        tk.Label(
            transports,
            text="Supported Transports",
            bg=BG_SURFACE,
            fg=INK_PRIMARY,
            font=(FONT_FAMILY, 9, "bold"),
            anchor="w",
        ).pack(fill="x")
        tk.Label(
            transports,
            text=(
                "• Raw TCP & Telnet GRBL (Sculpfun, Ortur, Atomstack, Longer, DIY ESP8266/ESP32, USR-WIFI)\n"
                "• WebSocket GRBL (MKS DLC32, FluidNC, Grbl_ESP32, ESP3D-WebUI, Creality WS)\n"
                "• Local HTTP GRBL Translator (xTool Wi-Fi)  &  Remote USB over Wi-Fi (any USB laser)"
            ),
            bg=BG_SURFACE,
            fg=INK_SECONDARY,
            font=(FONT_FAMILY, 8),
            justify="left",
            wraplength=440,
            anchor="w",
        ).pack(fill="x", pady=(4, 0))

        foot = tk.Frame(pad, bg=BG_WINDOW)
        foot.pack(fill="x")
        _make_button(
            foot,
            "Driver Setup",
            self._open_driver,
            padx=12,
            pady=5,
            bold=True,
        ).pack(side="left")
        _make_button(
            foot,
            "GitHub & Manual",
            lambda: webbrowser.open(APP_REPO_URL),
            padx=12,
            pady=5,
            bold=True,
        ).pack(side="left", padx=(8, 0))
        _make_button(foot, "Close", self.destroy, variant="primary", padx=16, pady=5).pack(
            side="right"
        )

    def _open_driver(self) -> None:
        self.destroy()
        if self._on_open_driver_setup:
            self._on_open_driver_setup()


class LightBridgeApp(tk.Tk):
    """Minimal, responsive desktop window for LightBridge."""

    def __init__(self) -> None:
        _enable_dpi_awareness()
        super().__init__()
        self.title(f"{APP_NAME} v{__version__}")
        self.configure(bg=BG_WINDOW)
        _apply_window_icon(self)

        self.config_data: AppConfig = load_config()
        self.bridge: Optional[LaserWifiBridge] = None
        self._busy = False
        self._console_queue: "queue.Queue[Tuple[str, str]]" = queue.Queue(maxsize=2000)
        self._console_visible = tk.BooleanVar(value=self.config_data.show_console)
        self._snapshot = BridgeSnapshot()

        self._configure_ttk_styles()
        self._build_ui()
        self._load_active_profile_into_ui()
        self._refresh_driver_badge()
        self._refresh_com_ports()
        self._fit_window_size(initial=True)

        self._tick_after_id: Optional[str] = None
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self._tick_after_id = self.after(120, self._ui_tick)

        if self.config_data.auto_start_bridge:
            self.after(400, self._start_bridge)

    def _configure_ttk_styles(self) -> None:
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure(
            "Clean.TCombobox",
            fieldbackground=BG_INPUT,
            background=BG_SUBTLE,
            foreground=INK_PRIMARY,
            arrowcolor=INK_SECONDARY,
            bordercolor=BORDER,
            lightcolor=BORDER,
            darkcolor=BORDER,
            padding=(6, 4),
        )
        style.map(
            "Clean.TCombobox",
            fieldbackground=[("readonly", BG_INPUT), ("disabled", BG_SUBTLE)],
            foreground=[("readonly", INK_PRIMARY), ("disabled", INK_MUTED)],
            selectbackground=[("readonly", BG_INPUT)],
            selectforeground=[("readonly", INK_PRIMARY)],
            bordercolor=[("focus", ACCENT_PRIMARY)],
        )

    def _build_ui(self) -> None:
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)

        self.main = tk.Frame(self, bg=BG_WINDOW, padx=18, pady=14)
        self.main.grid(row=0, column=0, sticky="nsew")
        self.main.columnconfigure(0, weight=1)

        # =====================================================================
        # Row 0: Top Header — App Title (Left) + Laser Profile Controls (Right)
        # =====================================================================
        header = tk.Frame(self.main, bg=BG_WINDOW)
        header.grid(row=0, column=0, sticky="ew", pady=(0, 12))
        header.columnconfigure(0, weight=1)

        title_frame = tk.Frame(header, bg=BG_WINDOW)
        title_frame.grid(row=0, column=0, sticky="w")
        tk.Label(
            title_frame,
            text=APP_NAME,
            bg=BG_WINDOW,
            fg=INK_PRIMARY,
            font=(FONT_FAMILY, 13, "bold"),
        ).grid(row=0, column=0, sticky="w")
        tk.Label(
            title_frame,
            text=f"v{__version__}",
            bg=BG_WINDOW,
            fg=INK_MUTED,
            font=(FONT_FAMILY, 9),
        ).grid(row=0, column=1, sticky="sw", padx=(6, 0), pady=(0, 2))

        prof_bar = tk.Frame(header, bg=BG_WINDOW)
        prof_bar.grid(row=0, column=1, sticky="e")

        tk.Label(
            prof_bar, text="Laser:", bg=BG_WINDOW, fg=INK_SECONDARY, font=(FONT_FAMILY, 9)
        ).grid(row=0, column=0, padx=(0, 6))

        self.profile_var = tk.StringVar()
        self.profile_combo = ttk.Combobox(
            prof_bar,
            textvariable=self.profile_var,
            state="readonly",
            width=22,
            style="Clean.TCombobox",
            font=(FONT_FAMILY, 9),
        )
        self.profile_combo.grid(row=0, column=1, padx=(0, 6))
        self.profile_combo.bind("<<ComboboxSelected>>", self._on_profile_selected)

        _make_button(prof_bar, "New", self._new_profile, padx=10, pady=4).grid(
            row=0, column=2, padx=(0, 4)
        )
        _make_button(prof_bar, "Save", self._save_current_profile, padx=10, pady=4).grid(
            row=0, column=3, padx=(0, 4)
        )
        self.remove_profile_btn = _make_button(
            prof_bar, "Remove", self._remove_profile, variant="danger", padx=10, pady=4
        )
        self.remove_profile_btn.grid(row=0, column=4)

        # =====================================================================
        # Row 1: Compact Status Strip
        # =====================================================================
        status_card = tk.Frame(
            self.main,
            bg=BG_SURFACE,
            padx=14,
            pady=10,
            highlightthickness=1,
            highlightbackground=BORDER,
        )
        status_card.grid(row=1, column=0, sticky="ew", pady=(0, 10))
        status_card.columnconfigure(1, weight=1)

        self.status_dot = StatusDot(status_card, size=10, color=INK_MUTED, bg=BG_SURFACE)
        self.status_dot.grid(row=0, column=0, padx=(0, 10))

        self.hero_title_var = tk.StringVar(value="Idle — Ready to create Virtual COM port")
        self.hero_title_lbl = tk.Label(
            status_card,
            textvariable=self.hero_title_var,
            bg=BG_SURFACE,
            fg=INK_PRIMARY,
            font=(FONT_FAMILY, 10, "bold"),
            anchor="w",
        )
        self.hero_title_lbl.grid(row=0, column=1, sticky="ew")

        self.copy_com_btn = _make_button(
            status_card, "Copy COM", self._copy_com_name, padx=10, pady=3
        )
        # Shown only when active

        sub_row = tk.Frame(status_card, bg=BG_SURFACE)
        sub_row.grid(row=1, column=0, columnspan=3, sticky="ew", pady=(6, 0))
        sub_row.columnconfigure(1, weight=1)

        self.detail_status_var = tk.StringVar(value="COM: Stopped   |   Wi-Fi: Disconnected")
        tk.Label(
            sub_row,
            textvariable=self.detail_status_var,
            bg=BG_SURFACE,
            fg=INK_SECONDARY,
            font=(FONT_FAMILY, 8),
            anchor="w",
        ).grid(row=0, column=0, sticky="w")

        self.traffic_var = tk.StringVar(value="TX 0 B  /  RX 0 B")
        tk.Label(
            sub_row,
            textvariable=self.traffic_var,
            bg=BG_SURFACE,
            fg=INK_MUTED,
            font=(FONT_MONO, 8),
            anchor="e",
        ).grid(row=0, column=1, sticky="e", padx=(12, 0))

        # =====================================================================
        # Row 2: Connection Card (Clean Responsive Grid)
        # =====================================================================
        conn_card = tk.Frame(
            self.main,
            bg=BG_SURFACE,
            padx=14,
            pady=12,
            highlightthickness=1,
            highlightbackground=BORDER,
        )
        conn_card.grid(row=2, column=0, sticky="ew", pady=(0, 10))
        conn_card.columnconfigure(0, weight=1)

        conn_hdr = tk.Frame(conn_card, bg=BG_SURFACE)
        conn_hdr.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        conn_hdr.columnconfigure(0, weight=1)

        tk.Label(
            conn_hdr,
            text="Connection",
            bg=BG_SURFACE,
            fg=INK_PRIMARY,
            font=(FONT_FAMILY, 10, "bold"),
        ).grid(row=0, column=0, sticky="w")

        _make_button(conn_hdr, "Scan Wi-Fi", self._open_scanner, padx=11, pady=4, bold=True).grid(
            row=0, column=1, padx=(0, 6)
        )
        self.test_btn = _make_button(
            conn_hdr, "Test Laser", self._run_laser_test, padx=11, pady=4, bold=True
        )
        self.test_btn.grid(row=0, column=2)

        # Preset row (compact Brand dropdown + compact Quick Port dropdown)
        preset_grid = tk.Frame(conn_card, bg=BG_SURFACE)
        preset_grid.grid(row=1, column=0, sticky="ew", pady=(0, 8))
        preset_grid.columnconfigure(1, weight=1)
        preset_grid.columnconfigure(3, weight=1)

        tk.Label(
            preset_grid, text="Brand", bg=BG_SURFACE, fg=INK_SECONDARY, font=(FONT_FAMILY, 9)
        ).grid(row=0, column=0, sticky="w", padx=(0, 8))

        self.brand_var = tk.StringVar(value=BRAND_PLACEHOLDER)
        self.brand_combo = ttk.Combobox(
            preset_grid,
            textvariable=self.brand_var,
            values=[p.label for p in BRAND_PRESETS],
            state="readonly",
            width=24,
            style="Clean.TCombobox",
            font=(FONT_FAMILY, 9),
        )
        self.brand_combo.grid(row=0, column=1, sticky="ew", padx=(0, 16))
        self.brand_combo.bind("<<ComboboxSelected>>", self._on_brand_preset_selected)

        tk.Label(
            preset_grid, text="Quick Port", bg=BG_SURFACE, fg=INK_SECONDARY, font=(FONT_FAMILY, 9)
        ).grid(row=0, column=2, sticky="w", padx=(0, 8))

        self.quick_port_var = tk.StringVar(value=QUICK_PORT_PLACEHOLDER)
        self.quick_port_combo = ttk.Combobox(
            preset_grid,
            textvariable=self.quick_port_var,
            values=[q[0] for q in QUICK_PORTS],
            state="readonly",
            width=21,
            style="Clean.TCombobox",
            font=(FONT_FAMILY, 9),
        )
        self.quick_port_combo.grid(row=0, column=3, sticky="ew")
        self.quick_port_combo.bind("<<ComboboxSelected>>", self._on_quick_port_selected)

        # Endpoint row (IP, Port, Transport, Mode/Path)
        ep_grid = tk.Frame(conn_card, bg=BG_SURFACE)
        ep_grid.grid(row=2, column=0, sticky="ew")
        ep_grid.columnconfigure(0, weight=3)  # IP
        ep_grid.columnconfigure(1, weight=1)  # Port
        ep_grid.columnconfigure(2, weight=2)  # Transport
        ep_grid.columnconfigure(3, weight=2)  # Mode / WS Path

        tk.Label(ep_grid, text="Laser IP", bg=BG_SURFACE, fg=INK_MUTED, font=(FONT_FAMILY, 8)).grid(
            row=0, column=0, sticky="w", pady=(0, 2)
        )
        tk.Label(ep_grid, text="Port", bg=BG_SURFACE, fg=INK_MUTED, font=(FONT_FAMILY, 8)).grid(
            row=0, column=1, sticky="w", padx=(10, 0), pady=(0, 2)
        )
        tk.Label(
            ep_grid, text="Transport", bg=BG_SURFACE, fg=INK_MUTED, font=(FONT_FAMILY, 8)
        ).grid(row=0, column=2, sticky="w", padx=(10, 0), pady=(0, 2))

        self.extra_label_var = tk.StringVar(value="Protocol")
        tk.Label(
            ep_grid,
            textvariable=self.extra_label_var,
            bg=BG_SURFACE,
            fg=INK_MUTED,
            font=(FONT_FAMILY, 8),
        ).grid(row=0, column=3, sticky="w", padx=(10, 0), pady=(0, 2))

        self.host_var = tk.StringVar()
        tk.Entry(
            ep_grid,
            textvariable=self.host_var,
            bg=BG_INPUT,
            fg=INK_PRIMARY,
            relief="flat",
            highlightthickness=1,
            highlightbackground=BORDER,
            highlightcolor=ACCENT_PRIMARY,
            font=(FONT_MONO, 10),
            width=16,
        ).grid(row=1, column=0, sticky="ew", ipady=4)

        self.port_var = tk.StringVar(value="")
        tk.Entry(
            ep_grid,
            textvariable=self.port_var,
            bg=BG_INPUT,
            fg=INK_PRIMARY,
            relief="flat",
            highlightthickness=1,
            highlightbackground=BORDER,
            highlightcolor=ACCENT_PRIMARY,
            font=(FONT_MONO, 10),
            width=7,
        ).grid(row=1, column=1, sticky="ew", padx=(10, 0), ipady=4)

        self.transport_var = tk.StringVar(value="TCP / Telnet")
        self.transport_combo = ttk.Combobox(
            ep_grid,
            textvariable=self.transport_var,
            values=["TCP / Telnet", "WebSocket GRBL", "xTool HTTP"],
            state="readonly",
            width=14,
            style="Clean.TCombobox",
            font=(FONT_FAMILY, 9),
        )
        self.transport_combo.grid(row=1, column=2, sticky="ew", padx=(10, 0))
        self.transport_combo.bind("<<ComboboxSelected>>", lambda _e: self._update_transport_controls())

        self.extra_slot = tk.Frame(ep_grid, bg=BG_SURFACE)
        self.extra_slot.grid(row=1, column=3, sticky="ew", padx=(10, 0))
        self.extra_slot.columnconfigure(0, weight=1)

        self.proto_var = tk.StringVar(value="Auto")
        self.proto_combo = ttk.Combobox(
            self.extra_slot,
            textvariable=self.proto_var,
            values=["Auto", "Raw TCP", "Telnet"],
            state="readonly",
            width=11,
            style="Clean.TCombobox",
            font=(FONT_FAMILY, 9),
        )
        self.ws_path_var = tk.StringVar(value="/")
        self.ws_path_entry = tk.Entry(
            self.extra_slot,
            textvariable=self.ws_path_var,
            bg=BG_INPUT,
            fg=INK_PRIMARY,
            relief="flat",
            highlightthickness=1,
            highlightbackground=BORDER,
            highlightcolor=ACCENT_PRIMARY,
            font=(FONT_MONO, 10),
            width=10,
        )
        self.xtool_info_lbl = tk.Label(
            self.extra_slot,
            text="/cmd + /cnc/data",
            bg=BG_SUBTLE,
            fg=INK_SECONDARY,
            font=(FONT_MONO, 8),
            padx=6,
            pady=5,
            anchor="w",
        )

        # Feedback / brand hint line (auto-wraps cleanly on resize)
        self.feedback_var = tk.StringVar(value="")
        self.feedback_lbl = tk.Label(
            conn_card,
            textvariable=self.feedback_var,
            bg=BG_SURFACE,
            fg=INK_MUTED,
            font=(FONT_FAMILY, 8),
            anchor="w",
            justify="left",
            wraplength=580,
        )
        self.feedback_lbl.grid(row=3, column=0, sticky="ew", pady=(8, 0))

        # =====================================================================
        # Row 3: Virtual COM Mode Card
        # =====================================================================
        com_card = tk.Frame(
            self.main,
            bg=BG_SURFACE,
            padx=14,
            pady=12,
            highlightthickness=1,
            highlightbackground=BORDER,
        )
        com_card.grid(row=3, column=0, sticky="ew", pady=(0, 12))
        com_card.columnconfigure(0, weight=1)

        com_hdr = tk.Frame(com_card, bg=BG_SURFACE)
        com_hdr.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        com_hdr.columnconfigure(0, weight=1)

        tk.Label(
            com_hdr,
            text="Virtual COM Mode",
            bg=BG_SURFACE,
            fg=INK_PRIMARY,
            font=(FONT_FAMILY, 10, "bold"),
        ).grid(row=0, column=0, sticky="w")

        self.driver_dot = StatusDot(com_hdr, size=8, color=ACCENT_WARN, bg=BG_SURFACE)
        self.driver_dot.grid(row=0, column=1, padx=(0, 5))

        self.driver_badge_var = tk.StringVar(value="Checking driver...")
        self.driver_badge = tk.Label(
            com_hdr,
            textvariable=self.driver_badge_var,
            bg=BG_SURFACE,
            fg=ACCENT_WARN,
            font=(FONT_FAMILY, 8, "bold"),
        )
        self.driver_badge.grid(row=0, column=2, padx=(0, 10))

        _make_button(com_hdr, "Driver Setup", self._open_driver_setup, padx=11, pady=4, bold=True).grid(
            row=0, column=3
        )

        self.backend_var = tk.StringVar(value=BACKEND_USBIP)

        modes_grid = tk.Frame(com_card, bg=BG_SURFACE)
        modes_grid.grid(row=1, column=0, sticky="ew")
        modes_grid.columnconfigure(0, weight=1)

        # Mode 1: Built-in Virtual USB COM
        tk.Radiobutton(
            modes_grid,
            text="Built-in Virtual USB COM  (Recommended, Secure Boot safe)",
            variable=self.backend_var,
            value=BACKEND_USBIP,
            command=self._update_backend_controls,
            bg=BG_SURFACE,
            fg=INK_PRIMARY,
            activebackground=BG_SURFACE,
            activeforeground=INK_PRIMARY,
            selectcolor=BG_SURFACE,
            font=(FONT_FAMILY, 9),
            anchor="w",
        ).grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 4))

        # Mode 2: Existing COM Pair
        tk.Radiobutton(
            modes_grid,
            text="Existing COM Pair  (SerialLoom / com0com)",
            variable=self.backend_var,
            value=BACKEND_COM_PAIR,
            command=self._update_backend_controls,
            bg=BG_SURFACE,
            fg=INK_PRIMARY,
            activebackground=BG_SURFACE,
            activeforeground=INK_PRIMARY,
            selectcolor=BG_SURFACE,
            font=(FONT_FAMILY, 9),
            anchor="w",
        ).grid(row=1, column=0, sticky="w", pady=(0, 4))

        self.com_pair_var = tk.StringVar()
        self.com_pair_combo = ttk.Combobox(
            modes_grid,
            textvariable=self.com_pair_var,
            state="readonly",
            width=18,
            style="Clean.TCombobox",
            font=(FONT_FAMILY, 9),
        )
        self.com_pair_combo.grid(row=1, column=1, sticky="e", padx=(10, 6), pady=(0, 4))

        self.refresh_com_btn = _make_button(
            modes_grid, "Refresh", self._refresh_com_ports, padx=10, pady=3, font_size=8, bold=True
        )
        self.refresh_com_btn.grid(row=1, column=2, sticky="e", pady=(0, 4))

        # Mode 3: Remote USB over Wi-Fi
        tk.Radiobutton(
            modes_grid,
            text="Remote USB over Wi-Fi  (Any brand via Pi usbipd)",
            variable=self.backend_var,
            value=BACKEND_REMOTE_USBIP,
            command=self._update_backend_controls,
            bg=BG_SURFACE,
            fg=INK_PRIMARY,
            activebackground=BG_SURFACE,
            activeforeground=INK_PRIMARY,
            selectcolor=BG_SURFACE,
            font=(FONT_FAMILY, 9),
            anchor="w",
        ).grid(row=2, column=0, sticky="w")

        self.remote_busid_var = tk.StringVar(value="")
        self.remote_busid_combo = ttk.Combobox(
            modes_grid,
            textvariable=self.remote_busid_var,
            width=18,
            style="Clean.TCombobox",
            font=(FONT_FAMILY, 9),
        )
        self.remote_busid_combo.grid(row=2, column=1, sticky="e", padx=(10, 6))

        self.list_remote_btn = _make_button(
            modes_grid, "List USB", self._list_remote_usb, padx=10, pady=3, font_size=8, bold=True
        )
        self.list_remote_btn.grid(row=2, column=2, sticky="e")

        # Options row
        opts_row = tk.Frame(com_card, bg=BG_SURFACE)
        opts_row.grid(row=2, column=0, sticky="ew", pady=(10, 0))

        self.reconnect_var = tk.BooleanVar(value=True)
        tk.Checkbutton(
            opts_row,
            text="Auto-reconnect Wi-Fi",
            variable=self.reconnect_var,
            bg=BG_SURFACE,
            fg=INK_SECONDARY,
            activebackground=BG_SURFACE,
            selectcolor=BG_SURFACE,
            font=(FONT_FAMILY, 8),
        ).grid(row=0, column=0, sticky="w", padx=(0, 16))

        self.dtr_reset_var = tk.BooleanVar(value=False)
        tk.Checkbutton(
            opts_row,
            text="Send GRBL reset (Ctrl-X) on DTR",
            variable=self.dtr_reset_var,
            bg=BG_SURFACE,
            fg=INK_SECONDARY,
            activebackground=BG_SURFACE,
            selectcolor=BG_SURFACE,
            font=(FONT_FAMILY, 8),
        ).grid(row=0, column=1, sticky="w", padx=(0, 16))

        self.sync_frame_var = tk.BooleanVar(value=True)
        tk.Checkbutton(
            opts_row,
            text="Sync continuous framing",
            variable=self.sync_frame_var,
            bg=BG_SURFACE,
            fg=INK_SECONDARY,
            activebackground=BG_SURFACE,
            selectcolor=BG_SURFACE,
            font=(FONT_FAMILY, 8),
        ).grid(row=0, column=2, sticky="w")

        # =====================================================================
        # Row 4: Primary Action Bar
        # =====================================================================
        action_bar = tk.Frame(self.main, bg=BG_WINDOW)
        action_bar.grid(row=4, column=0, sticky="ew")
        action_bar.columnconfigure(0, weight=1)

        self.toggle_btn = _make_button(
            action_bar,
            "Connect & Create Virtual COM",
            self._toggle_bridge,
            variant="primary",
            padx=18,
            pady=9,
            font_size=10,
            bold=True,
        )
        self.toggle_btn.grid(row=0, column=0, sticky="ew", padx=(0, 10))

        self.console_toggle_btn = _make_button(
            action_bar,
            "Console",
            self._toggle_console_click,
            padx=14,
            pady=9,
            font_size=9,
            bold=True,
        )
        self.console_toggle_btn.grid(row=0, column=1, sticky="e", padx=(0, 6))

        self.info_btn = _make_button(
            action_bar,
            "Info",
            self._open_info_dialog,
            padx=14,
            pady=9,
            font_size=9,
            bold=True,
        )
        self.info_btn.grid(row=0, column=2, sticky="e")

        # =====================================================================
        # Row 5: Collapsible Live Console
        # =====================================================================
        self.console_card = tk.Frame(
            self.main,
            bg=BG_SURFACE,
            padx=12,
            pady=10,
            highlightthickness=1,
            highlightbackground=BORDER,
        )
        self.console_card.columnconfigure(0, weight=1)
        self.console_card.rowconfigure(1, weight=1)

        console_hdr = tk.Frame(self.console_card, bg=BG_SURFACE)
        console_hdr.grid(row=0, column=0, sticky="ew", pady=(0, 6))
        console_hdr.columnconfigure(0, weight=1)

        tk.Label(
            console_hdr,
            text="Console & Log",
            bg=BG_SURFACE,
            fg=INK_PRIMARY,
            font=(FONT_FAMILY, 9, "bold"),
        ).grid(row=0, column=0, sticky="w")

        for col_idx, (lbl, cmd) in enumerate(
            [
                ("?", lambda: self._send_console_cmd("?")),
                ("$I", lambda: self._send_console_cmd("$I")),
                ("Reset", lambda: self._send_console_cmd("\x18")),
                ("Copy", self._copy_console),
                ("Clear", self._clear_console),
            ],
            start=1,
        ):
            _make_button(console_hdr, lbl, cmd, padx=8, pady=2, font_size=8).grid(
                row=0, column=col_idx, padx=(4, 0)
            )

        text_wrap = tk.Frame(self.console_card, bg=BG_CONSOLE)
        text_wrap.grid(row=1, column=0, sticky="nsew")
        text_wrap.columnconfigure(0, weight=1)
        text_wrap.rowconfigure(0, weight=1)

        self.console_text = tk.Text(
            text_wrap,
            bg=BG_CONSOLE,
            fg="#E5E7EB",
            borderwidth=0,
            highlightthickness=0,
            font=(FONT_MONO, 9),
            height=7,
            state="disabled",
            wrap="word",
        )
        self.console_text.grid(row=0, column=0, sticky="nsew", padx=6, pady=6)
        self.console_text.tag_configure("INFO", foreground="#93C5FD")
        self.console_text.tag_configure("WARN", foreground="#FCD34D")
        self.console_text.tag_configure("TX", foreground="#FDA4AF")
        self.console_text.tag_configure("RX", foreground="#86EFAC")

        csb = ttk.Scrollbar(text_wrap, orient="vertical", command=self.console_text.yview)
        csb.grid(row=0, column=1, sticky="ns")
        self.console_text.configure(yscrollcommand=csb.set)

        cmd_row = tk.Frame(self.console_card, bg=BG_SURFACE)
        cmd_row.grid(row=2, column=0, sticky="ew", pady=(6, 0))
        cmd_row.columnconfigure(0, weight=1)

        self.cmd_var = tk.StringVar()
        cmd_entry = tk.Entry(
            cmd_row,
            textvariable=self.cmd_var,
            bg=BG_INPUT,
            fg=INK_PRIMARY,
            relief="flat",
            highlightthickness=1,
            highlightbackground=BORDER,
            highlightcolor=ACCENT_PRIMARY,
            font=(FONT_MONO, 9),
        )
        cmd_entry.grid(row=0, column=0, sticky="ew", ipady=4, padx=(0, 8))
        cmd_entry.bind("<Return>", lambda _e: self._send_manual_entry())

        _make_button(cmd_row, "Send", self._send_manual_entry, padx=12, pady=3).grid(
            row=0, column=1
        )

        # Keep feedback label wraplength synced with window resize so text never clips
        self.main.bind("<Configure>", self._on_main_resize)
        self._apply_console_visibility(resize=False)

    def _on_main_resize(self, event) -> None:
        avail = max(320, event.width - 70)
        if abs(int(self.feedback_lbl.cget("wraplength")) - avail) > 12:
            self.feedback_lbl.configure(wraplength=avail)

    def _fit_window_size(self, initial: bool = False) -> None:
        """Measure actual required size and set clean minsize + geometry with zero clipping."""
        self.update_idletasks()
        req_w = max(650, self.main.winfo_reqwidth() + 8)
        req_h = self.main.winfo_reqheight() + 8
        self.minsize(req_w, req_h)
        if initial:
            self.geometry(f"{req_w + 30}x{req_h + 10}")
        else:
            cur_w = max(req_w, self.winfo_width())
            self.geometry(f"{cur_w}x{req_h + 8}")

    # --- Helpers ---

    def _transport_to_label(self, code: str) -> str:
        return {
            TRANSPORT_TCP: "TCP / Telnet",
            TRANSPORT_WEBSOCKET: "WebSocket GRBL",
            TRANSPORT_XTOOL_HTTP: "xTool HTTP",
        }.get(code, "TCP / Telnet")

    def _label_to_transport(self, label: str) -> str:
        if "WebSocket" in label:
            return TRANSPORT_WEBSOCKET
        if "xTool" in label:
            return TRANSPORT_XTOOL_HTTP
        return TRANSPORT_TCP

    def _proto_to_label(self, code: str) -> str:
        return {
            PROTOCOL_AUTO: "Auto",
            PROTOCOL_RAW: "Raw TCP",
            PROTOCOL_TELNET: "Telnet",
        }.get(code, "Auto")

    def _label_to_proto(self, label: str) -> str:
        if "Raw" in label:
            return PROTOCOL_RAW
        if "Telnet" in label:
            return PROTOCOL_TELNET
        return PROTOCOL_AUTO

    def _sync_quick_port_display(self) -> None:
        raw_port = self.port_var.get().strip()
        if not raw_port:
            self.quick_port_var.set(QUICK_PORT_PLACEHOLDER)
            return
        try:
            p = int(raw_port)
        except ValueError:
            self.quick_port_var.set(QUICK_PORT_PLACEHOLDER)
            return
        tr = self._label_to_transport(self.transport_var.get())
        ws_p = self.ws_path_var.get().strip() or "/"
        for label, qp, qtr, qws, _ in QUICK_PORTS:
            if qp == p and qtr == tr and (qtr != TRANSPORT_WEBSOCKET or qws == ws_p):
                self.quick_port_var.set(label)
                return
        self.quick_port_var.set(QUICK_PORT_PLACEHOLDER)

    def _on_quick_port_selected(self, _event=None) -> None:
        chosen = self.quick_port_var.get()
        for label, qp, qtr, qws, qproto in QUICK_PORTS:
            if label == chosen:
                self.port_var.set(str(qp))
                self.transport_var.set(self._transport_to_label(qtr))
                self.ws_path_var.set(qws)
                self.proto_var.set(self._proto_to_label(qproto))
                if qp == 3240:
                    self.backend_var.set(BACKEND_REMOTE_USBIP)
                    self._update_backend_controls()
                self._update_transport_controls()
                return

    def _on_brand_preset_selected(self, _event=None) -> None:
        preset = PRESET_BY_LABEL.get(self.brand_var.get())
        if not preset:
            return
        self.port_var.set(str(preset.port))
        self.transport_var.set(self._transport_to_label(preset.transport))
        self.proto_var.set(self._proto_to_label(preset.protocol))
        self.ws_path_var.set(preset.ws_path)
        self.backend_var.set(preset.backend)
        self.feedback_var.set(preset.notes)
        self.feedback_lbl.configure(fg=INK_MUTED)
        self._update_transport_controls()
        self._update_backend_controls()
        self._sync_quick_port_display()

    def _update_transport_controls(self) -> None:
        tr = self._label_to_transport(self.transport_var.get())
        self.proto_combo.grid_forget()
        self.ws_path_entry.grid_forget()
        self.xtool_info_lbl.grid_forget()
        if tr == TRANSPORT_TCP:
            self.extra_label_var.set("Protocol")
            self.proto_combo.grid(row=0, column=0, sticky="ew")
        elif tr == TRANSPORT_WEBSOCKET:
            self.extra_label_var.set("WS Path")
            self.ws_path_entry.grid(row=0, column=0, sticky="ew", ipady=4)
        else:
            self.extra_label_var.set("HTTP API")
            self.xtool_info_lbl.grid(row=0, column=0, sticky="ew")

    # --- Profile management (New / Select / Save / Remove) ---

    def _load_active_profile_into_ui(self) -> None:
        names = [p.name for p in self.config_data.profiles]
        self.profile_combo.configure(values=names)
        prof = self.config_data.active_profile()

        if prof is None:
            self.profile_var.set(NO_LASER_PLACEHOLDER)
            self.brand_var.set(BRAND_PLACEHOLDER)
            self.quick_port_var.set(QUICK_PORT_PLACEHOLDER)
            self.host_var.set("")
            self.port_var.set("")
            self.transport_var.set("TCP / Telnet")
            self.proto_var.set("Auto")
            self.ws_path_var.set("/")
            self.backend_var.set(BACKEND_USBIP)
            self.com_pair_var.set("")
            self.remote_busid_var.set("")
            self.reconnect_var.set(True)
            self.dtr_reset_var.set(False)
            self.sync_frame_var.set(True)
            self.feedback_var.set(
                "Choose a Brand or Quick Port, or click Scan Wi-Fi to detect your laser."
            )
            self.feedback_lbl.configure(fg=INK_MUTED)
            self._update_transport_controls()
            self._update_backend_controls()
            _set_button_enabled(self.remove_profile_btn, False)
            return

        self.profile_var.set(prof.name)
        preset = PRESET_BY_KEY.get(prof.brand_preset)
        if preset:
            self.brand_var.set(preset.label)
            self.feedback_var.set(preset.notes)
        else:
            self.brand_var.set(BRAND_PLACEHOLDER)
            self.feedback_var.set("")
        self.feedback_lbl.configure(fg=INK_MUTED)
        self.host_var.set(prof.host)
        self.port_var.set(str(prof.port) if prof.port else "")
        self.transport_var.set(self._transport_to_label(prof.transport))
        self.proto_var.set(self._proto_to_label(prof.protocol))
        self.ws_path_var.set(prof.ws_path)
        self.backend_var.set(prof.backend)
        self.com_pair_var.set(prof.bridge_com_port)
        self.remote_busid_var.set(prof.remote_usbip_busid)
        self.reconnect_var.set(prof.auto_reconnect)
        self.dtr_reset_var.set(prof.reset_on_dtr)
        self.sync_frame_var.set(prof.sync_frame_loops)
        self._update_transport_controls()
        self._update_backend_controls()
        self._sync_quick_port_display()
        _set_button_enabled(self.remove_profile_btn, True)

    def _collect_profile_from_ui(self, require_host: bool = True) -> Optional[LaserProfile]:
        host = self.host_var.get().strip()
        if require_host and not host:
            messagebox.showwarning(APP_NAME, "Please enter your laser's Wi-Fi IP address.")
            return None
        raw_port = self.port_var.get().strip()
        if not raw_port:
            if require_host:
                messagebox.showwarning(
                    APP_NAME, "Please enter a port or choose a Brand / Quick Port."
                )
                return None
            port = 23
        else:
            try:
                port = int(raw_port)
                if not (1 <= port <= 65535):
                    raise ValueError()
            except ValueError:
                messagebox.showwarning(APP_NAME, "Port must be a number between 1 and 65535.")
                return None

        active = self.config_data.active_profile()
        prof = active if active is not None else LaserProfile(name="Unsaved Laser")
        preset = PRESET_BY_LABEL.get(self.brand_var.get())
        prof.brand_preset = preset.key if preset else ""
        prof.host = host
        prof.port = port
        prof.transport = self._label_to_transport(self.transport_var.get())
        prof.protocol = self._label_to_proto(self.proto_var.get())
        ws_path = self.ws_path_var.get().strip() or "/"
        prof.ws_path = ws_path if ws_path.startswith("/") else "/" + ws_path
        prof.backend = self.backend_var.get()
        selected_com = self.com_pair_var.get().strip()
        prof.bridge_com_port = selected_com.split(" ", 1)[0] if selected_com else ""
        selected_bus = self.remote_busid_var.get().strip()
        prof.remote_usbip_busid = selected_bus.split(" ", 1)[0] if selected_bus else ""
        prof.auto_reconnect = bool(self.reconnect_var.get())
        prof.reset_on_dtr = bool(self.dtr_reset_var.get())
        prof.sync_frame_loops = bool(self.sync_frame_var.get())
        return prof

    def _on_profile_selected(self, _event=None) -> None:
        idx = self.profile_combo.current()
        if 0 <= idx < len(self.config_data.profiles):
            self.config_data.active_profile_index = idx
            self._load_active_profile_into_ui()

    def _new_profile(self, name: Optional[str] = None) -> None:
        if name is None:
            name = simpledialog.askstring(APP_NAME, "New laser name:", parent=self)
        if not name or not name.strip():
            return
        self.config_data.profiles.append(LaserProfile(name=name.strip(), host="", port=23))
        self.config_data.active_profile_index = len(self.config_data.profiles) - 1
        save_config(self.config_data)
        self._load_active_profile_into_ui()
        self.port_var.set("")
        self.quick_port_var.set(QUICK_PORT_PLACEHOLDER)
        self._enqueue_console("INFO", f"Created laser profile '{name.strip()}'.")

    def _save_current_profile(self, name_if_empty: Optional[str] = None) -> None:
        active = self.config_data.active_profile()
        if active is None:
            name = name_if_empty
            if name is None:
                name = simpledialog.askstring(
                    APP_NAME, "Name this laser profile to save:", parent=self
                )
            if not name or not name.strip():
                return
            prof = self._collect_profile_from_ui(require_host=False)
            if prof is None:
                return
            prof.name = name.strip()
            self.config_data.profiles.append(prof)
            self.config_data.active_profile_index = len(self.config_data.profiles) - 1
            self.config_data.show_console = bool(self._console_visible.get())
            save_config(self.config_data)
            self._load_active_profile_into_ui()
            self.feedback_var.set(f"Saved profile '{prof.name}'.")
            self.feedback_lbl.configure(fg=ACCENT_OK)
            self._enqueue_console("INFO", f"Saved profile '{prof.name}'.")
            return

        prof = self._collect_profile_from_ui(require_host=False)
        if prof is None:
            return
        self.config_data.show_console = bool(self._console_visible.get())
        save_config(self.config_data)
        self.feedback_var.set(f"Saved profile '{prof.name}'.")
        self.feedback_lbl.configure(fg=ACCENT_OK)
        self._enqueue_console("INFO", f"Saved profile '{prof.name}'.")

    def _remove_profile(self, confirm: bool = True) -> None:
        prof = self.config_data.active_profile()
        if prof is None:
            return
        if confirm:
            ok = messagebox.askyesno(
                APP_NAME,
                f"Remove laser profile '{prof.name}'?",
                parent=self,
            )
            if not ok:
                return
        idx = self.config_data.active_profile_index
        removed_name = prof.name
        del self.config_data.profiles[idx]
        if self.config_data.profiles:
            self.config_data.active_profile_index = max(0, idx - 1)
        else:
            self.config_data.active_profile_index = -1
        save_config(self.config_data)
        self._load_active_profile_into_ui()
        self.feedback_var.set(f"Removed profile '{removed_name}'.")
        self.feedback_lbl.configure(fg=INK_SECONDARY)
        self._enqueue_console("INFO", f"Removed profile '{removed_name}'.")

    # --- Controls & Drivers ---

    def _refresh_driver_badge(self) -> None:
        exe = find_usbip_exe()
        if exe:
            self.driver_badge_var.set("usbip-win2 Ready")
            self.driver_badge.configure(fg=ACCENT_OK)
            self.driver_dot.set_color(ACCENT_OK)
        else:
            self.driver_badge_var.set("usbip-win2 Not Installed")
            self.driver_badge.configure(fg=ACCENT_WARN)
            self.driver_dot.set_color(ACCENT_WARN)

    def _refresh_com_ports(self) -> None:
        ports = list_serial_ports()
        labels = [p.label for p in ports]
        self.com_pair_combo.configure(values=labels)
        cur = self.com_pair_var.get()
        if not cur and labels:
            self.com_pair_var.set(labels[0])

    def _update_backend_controls(self) -> None:
        mode = self.backend_var.get()
        is_pair = mode == BACKEND_COM_PAIR
        is_remote = mode == BACKEND_REMOTE_USBIP
        self.com_pair_combo.configure(state="readonly" if is_pair else "disabled")
        _set_button_enabled(self.refresh_com_btn, is_pair)
        self.remote_busid_combo.configure(state="normal" if is_remote else "disabled")
        _set_button_enabled(self.list_remote_btn, is_remote)

    def _list_remote_usb(self) -> None:
        host = self.host_var.get().strip()
        if not host:
            messagebox.showwarning(APP_NAME, "Enter the IP address of your remote USB/IP host.")
            return
        try:
            port = int(self.port_var.get().strip() or "3240")
        except ValueError:
            port = 3240
        self.feedback_var.set(f"Listing remote USB devices on {host}:{port}...")
        self.feedback_lbl.configure(fg=INK_SECONDARY)

        def _worker() -> None:
            ok, msg, devs = list_remote_usbip_devices(host, port)

            def _done() -> None:
                self.feedback_var.set(msg)
                self.feedback_lbl.configure(fg=ACCENT_OK if ok and devs else ACCENT_WARN)
                if devs:
                    labels = [f"{b} — {d}" for b, d in devs]
                    self.remote_busid_combo.configure(values=labels)
                    self.remote_busid_var.set(labels[0])

            self.after(0, _done)

        threading.Thread(target=_worker, daemon=True).start()

    def _open_scanner(self) -> None:
        ScannerDialog(self, on_select=self._apply_scanned_laser)

    def _apply_scanned_laser(self, hit: DiscoveredLaser) -> None:
        self.host_var.set(hit.ip)
        self.port_var.set(str(hit.port))
        self.transport_var.set(self._transport_to_label(hit.transport))
        self.ws_path_var.set(hit.ws_path)
        if "Creality" in hit.brand_hint:
            self.brand_var.set(PRESET_BY_KEY["creality_falcon_ws"].label)
        elif "Sculpfun TS1" in hit.brand_hint:
            self.brand_var.set(PRESET_BY_KEY["sculpfun_ts1"].label)
            self.proto_var.set("Raw TCP")
        elif hit.transport == TRANSPORT_XTOOL_HTTP:
            self.brand_var.set(PRESET_BY_KEY["xtool_wifi"].label)
        elif hit.transport == TRANSPORT_WEBSOCKET:
            self.brand_var.set(PRESET_BY_KEY["mks_fluidnc_ws"].label)
        self._update_transport_controls()
        self._sync_quick_port_display()
        self.feedback_var.set(f"Selected: {hit.display_label}")
        self.feedback_lbl.configure(fg=ACCENT_OK)
        self._enqueue_console("INFO", f"Selected discovered laser: {hit.display_label}")

    def _open_driver_setup(self) -> None:
        DriverSetupDialog(self, on_recheck=self._refresh_driver_badge)

    def _open_info_dialog(self) -> None:
        InfoDialog(self, on_open_driver_setup=self._open_driver_setup)

    def _run_laser_test(self) -> None:
        if self.bridge is not None:
            self.feedback_var.set(
                "Bridge is already active — disconnect first before running Test Laser (some boards allow only 1 TCP client)."
            )
            self.feedback_lbl.configure(fg=ACCENT_WARN)
            return
        prof = self._collect_profile_from_ui()
        if prof is None:
            return
        self.test_btn.configure(state="disabled")
        self.feedback_var.set(f"Testing {prof.host}:{prof.port} ({prof.transport})...")
        self.feedback_lbl.configure(fg=INK_SECONDARY)

        def _worker() -> None:
            if prof.backend == BACKEND_REMOTE_USBIP:
                ok, msg, devs = list_remote_usbip_devices(prof.host, prof.port)
                if ok and devs:
                    msg = f"Remote USB OK — {', '.join(f'{b} ({d})' for b, d in devs[:3])}"
            elif prof.transport == TRANSPORT_WEBSOCKET:
                cr_ok, cr_msg = (False, "")
                if prof.port == 8080:
                    cr_ok, cr_msg = probe_creality_falcon(prof.host, prof.port)
                ok, msg = test_websocket_connection(prof.host, prof.port, prof.ws_path)
                if cr_ok and not ok:
                    ok, msg = True, cr_msg
                elif cr_ok and ok:
                    msg = f"{cr_msg} | {msg}"
            elif prof.transport == TRANSPORT_XTOOL_HTTP:
                ok, msg = test_xtool_connection(prof.host, prof.port)
            else:
                ok, msg = test_grbl_connection(prof.host, prof.port, prof.protocol)

            def _done() -> None:
                self.test_btn.configure(state="normal")
                self.feedback_var.set(msg)
                self.feedback_lbl.configure(fg=ACCENT_OK if ok else ACCENT_DANGER)
                self._enqueue_console("INFO" if ok else "WARN", msg)

            self.after(0, _done)

        threading.Thread(target=_worker, daemon=True).start()

    # --- Bridge Start / Stop ---

    def _toggle_bridge(self) -> None:
        if self._busy:
            return
        if self.bridge is not None:
            self._stop_bridge()
        else:
            self._start_bridge()

    def _start_bridge(self) -> None:
        prof = self._collect_profile_from_ui()
        if prof is None:
            return

        if prof.backend in (BACKEND_USBIP, BACKEND_REMOTE_USBIP) and find_usbip_exe() is None:
            self._open_driver_setup()
            return

        self.config_data.show_console = bool(self._console_visible.get())
        save_config(self.config_data)

        self._busy = True
        self.toggle_btn.configure(state="disabled", text="Starting Virtual COM...")
        self.status_dot.set_color(ACCENT_WARN)
        self.hero_title_var.set("Creating Virtual COM port and connecting...")

        bridge = LaserWifiBridge(
            profile=prof,
            on_log=lambda lvl, msg: self._enqueue_console(lvl, msg),
            on_console_data=self._on_bridge_console_bytes,
            on_state_change=self._on_bridge_state,
        )

        def _worker() -> None:
            ok, msg = bridge.start()

            def _done() -> None:
                self._busy = False
                if ok:
                    self.bridge = bridge
                    _set_button_style(self.toggle_btn, "stop")
                    self.toggle_btn.configure(state="normal", text="Disconnect & Remove Virtual COM")
                    self._on_bridge_state(bridge.get_snapshot())
                else:
                    self.bridge = None
                    _set_button_style(self.toggle_btn, "primary")
                    self.toggle_btn.configure(state="normal", text="Connect & Create Virtual COM")
                    self.status_dot.set_color(ACCENT_DANGER)
                    self.hero_title_var.set("Could not start bridge")
                    messagebox.showerror(APP_NAME, msg)

            self.after(0, _done)

        threading.Thread(target=_worker, daemon=True).start()

    def _stop_bridge(self) -> None:
        if self.bridge is None:
            return
        self._busy = True
        self.toggle_btn.configure(state="disabled", text="Stopping...")
        bridge = self.bridge
        self.bridge = None

        def _worker() -> None:
            bridge.stop()

            def _done() -> None:
                self._busy = False
                self._snapshot = BridgeSnapshot()
                _set_button_style(self.toggle_btn, "primary")
                self.toggle_btn.configure(state="normal", text="Connect & Create Virtual COM")
                self._render_snapshot(self._snapshot)

            self.after(0, _done)

        threading.Thread(target=_worker, daemon=True).start()

    def _on_bridge_state(self, snap: BridgeSnapshot) -> None:
        self._snapshot = snap

    def _on_bridge_console_bytes(self, direction: str, data: bytes) -> None:
        if not self._console_visible.get():
            return
        text = data.decode("ascii", errors="replace").replace("\r", "")
        for line in text.splitlines():
            clean = line.strip()
            if clean:
                self._enqueue_console(
                    direction, f"{direction} {'>>' if direction == 'TX' else '<<'} {clean}"
                )

    def _enqueue_console(self, tag: str, line: str) -> None:
        try:
            self._console_queue.put_nowait((tag, line))
        except queue.Full:
            pass

    def _render_snapshot(self, snap: BridgeSnapshot) -> None:
        if not snap.running:
            self.status_dot.set_color(INK_MUTED)
            self.hero_title_var.set("Idle — Ready to create Virtual COM port")
            self.copy_com_btn.grid_forget()
            self.detail_status_var.set("COM: Stopped   |   Wi-Fi: Disconnected")
            self.traffic_var.set("TX 0 B  /  RX 0 B")
            return

        if snap.virtual_com_port and snap.tcp_connected:
            self.status_dot.set_color(ACCENT_OK)
            if snap.backend in (BACKEND_USBIP, BACKEND_REMOTE_USBIP):
                self.hero_title_var.set(
                    f"{snap.virtual_com_port} Ready — Select {snap.virtual_com_port} in your laser software"
                )
            else:
                self.hero_title_var.set(f"Bridging {snap.virtual_com_port} <-> {snap.stats.tcp_endpoint}")
            self.copy_com_btn.grid(row=0, column=2, sticky="e", padx=(8, 0))
        elif snap.virtual_com_port:
            self.status_dot.set_color(ACCENT_WARN)
            self.hero_title_var.set(
                f"{snap.virtual_com_port} Ready — Connecting to {snap.stats.tcp_endpoint}..."
            )
            self.copy_com_btn.grid(row=0, column=2, sticky="e", padx=(8, 0))
        else:
            self.status_dot.set_color(ACCENT_WARN)
            self.hero_title_var.set(snap.com_status)

        self.detail_status_var.set(f"COM: {snap.com_status}   |   Wi-Fi: {snap.tcp_status}")
        st = snap.stats
        self.traffic_var.set(
            f"TX {_fmt_bytes(st.tx_bytes)} ({_fmt_rate(st.tx_bps)})  /  "
            f"RX {_fmt_bytes(st.rx_bytes)} ({_fmt_rate(st.rx_bps)})"
        )

    def _ui_tick(self) -> None:
        if self.bridge is not None and not self._busy:
            self._snapshot = self.bridge.get_snapshot()
            self._render_snapshot(self._snapshot)

        drained = 0
        if not self._console_queue.empty():
            self.console_text.configure(state="normal")
            while drained < 40:
                try:
                    tag, line = self._console_queue.get_nowait()
                except queue.Empty:
                    break
                stamp = time.strftime("%H:%M:%S")
                self.console_text.insert("end", f"[{stamp}] {line}\n", tag)
                drained += 1
            line_count = int(self.console_text.index("end-1c").split(".")[0])
            if line_count > 400:
                self.console_text.delete("1.0", f"{line_count - 400}.0")
            self.console_text.see("end")
            self.console_text.configure(state="disabled")

        self._tick_after_id = self.after(120, self._ui_tick)

    def _copy_com_name(self) -> None:
        com = self._snapshot.virtual_com_port
        if com:
            self.clipboard_clear()
            self.clipboard_append(com)
            self.feedback_var.set(f"Copied {com} to clipboard.")
            self.feedback_lbl.configure(fg=ACCENT_OK)

    def _toggle_console_click(self) -> None:
        self._console_visible.set(not self._console_visible.get())
        self._apply_console_visibility(resize=True)

    def _apply_console_visibility(self, resize: bool = True) -> None:
        if self._console_visible.get():
            self.console_card.grid(row=5, column=0, sticky="nsew", pady=(10, 0))
            self.main.rowconfigure(5, weight=1)
            self.console_toggle_btn.configure(text="Hide Console")
        else:
            self.console_card.grid_forget()
            self.main.rowconfigure(5, weight=0)
            self.console_toggle_btn.configure(text="Console")
        if resize:
            self._fit_window_size(initial=False)

    def _send_console_cmd(self, cmd: str) -> None:
        if self.bridge is None:
            self._enqueue_console("WARN", "Connect the bridge first before sending GRBL commands.")
            return
        self.bridge.send_manual_command(cmd)

    def _send_manual_entry(self) -> None:
        text = self.cmd_var.get().strip()
        if not text:
            return
        self.cmd_var.set("")
        self._send_console_cmd(text)

    def _copy_console(self) -> None:
        text = self.console_text.get("1.0", "end-1c")
        if text:
            self.clipboard_clear()
            self.clipboard_append(text)
            self.feedback_var.set("Copied console log to clipboard.")
            self.feedback_lbl.configure(fg=ACCENT_OK)

    def _clear_console(self) -> None:
        self.console_text.configure(state="normal")
        self.console_text.delete("1.0", "end")
        self.console_text.configure(state="disabled")

    def destroy(self) -> None:
        if self._tick_after_id is not None:
            try:
                self.after_cancel(self._tick_after_id)
            except Exception:
                pass
            self._tick_after_id = None
        super().destroy()

    def _on_close(self) -> None:
        if self.bridge is not None:
            self.bridge.stop()
            self.bridge = None
        self.destroy()


def launch_gui() -> None:
    app = LightBridgeApp()
    app.mainloop()
