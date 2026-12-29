"""
LightBridge TS1 — Open-Source Firmware Flasher & Factory Backup Tool
Styled after the LightBridge TS1 Slate-Grey Dark UI with rounded controls.
For Sculpfun TS1 ("Sculpfun Screen V1.1", ESP32-WROOM-32U 8 MB).

Features:
  1. One-click 8 MB Factory Flash Backup (read-flash 0x0 0x800000) before flashing
  2. One-click Flash of LightBridge TS1 Firmware (ESP32 only — never touches STM32!)
  3. One-click Restore of a saved 8 MB factory backup .bin
  4. Real-time percentage progress bar parsed directly from esptool output
"""

from __future__ import annotations

import ctypes
import io
import os
import re
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import serial.tools.list_ports

if sys.platform == "win32":
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass

APP_TITLE = "LightBridge TS1 Flasher"
FLASH_BAUD = "230400"
BACKUP_BAUD = "115200"

# Verified LightBridge TS1 Slate-Grey Dark Palette
DARK = {
    "bg": "#20242C",
    "topbar": "#282E3A",
    "card": "#303642",
    "soft": "#3C4452",
    "soft_hi": "#4A5466",
    "border": "#4C566A",
    "ink": "#ECEFF4",
    "dim": "#9EA8B8",
    "blue": "#4882EE",
    "blue_hi": "#5A92FF",
    "green": "#3ABC76",
    "green_hi": "#48CC84",
    "orange": "#EE8A34",
    "orange_hi": "#FA9A46",
    "red": "#DC4444",
    "warn_bg": "#332A22",
    "warn_bd": "#B8732A",
    "warn_fg": "#F5CA92",
    "con_bg": "#151921",
    "con_fg": "#D8DEE9",
    "con_ok": "#56D38C",
    "con_err": "#F06A6A",
    "con_tx": "#7AA8F8",
    "tile_hover": "#394150",
}


def resource_dir() -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)
    return Path(__file__).resolve().parent


def find_bundled_bins() -> tuple[Path | None, Path | None, Path | None, Path | None]:
    """Return (merged_bin, bootloader_bin, partitions_bin, app_bin) if present."""
    base = resource_dir()
    candidates = [
        base / "firmware",
        base.parent / "dist",
        base.parent / "build",
        base,
    ]
    merged = boot = part = app = None
    for d in candidates:
        if not d.exists():
            continue
        if merged is None:
            matches = sorted(d.glob("LightBridgeTS1*_merged.bin"), key=lambda p: p.stat().st_mtime, reverse=True)
            if matches:
                merged = matches[0]
        if boot is None and (d / "LightBridgeTS1.ino.bootloader.bin").exists():
            boot = d / "LightBridgeTS1.ino.bootloader.bin"
        if part is None and (d / "LightBridgeTS1.ino.partitions.bin").exists():
            part = d / "LightBridgeTS1.ino.partitions.bin"
        if app is None and (d / "LightBridgeTS1.ino.bin").exists():
            app = d / "LightBridgeTS1.ino.bin"
    return merged, boot, part, app


class _StreamRedirect(io.TextIOBase):
    def __init__(self, emit_fn):
        self._emit = emit_fn
        self._buf = ""

    def write(self, s: str) -> int:
        if not s:
            return 0
        self._buf += s.replace("\r", "\n")
        while "\n" in self._buf:
            line, self._buf = self._buf.split("\n", 1)
            line = line.strip()
            if line:
                self._emit(line)
        return len(s)

    def flush(self):
        if self._buf.strip():
            self._emit(self._buf.strip())
            self._buf = ""


def _round_rect(cv: tk.Canvas, x1, y1, x2, y2, r, **kw):
    pts = [
        x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r,
        x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2,
        x1, y2, x1, y2 - r, x1, y1 + r, x1, y1,
    ]
    return cv.create_polygon(pts, smooth=True, **kw)


class TS1RoundedButton(tk.Canvas):
    """Tactile Dark UI button with smooth rounded corners."""

    def __init__(
        self,
        parent,
        text: str,
        command,
        width: int = 122,
        height: int = 34,
        radius: int = 10,
        bg_key: str = "blue",
        hover_key: str = "blue_hi",
        fg_color: str = "#FFFFFF",
        border_key: str | None = None,
        parent_bg: str = DARK["card"],
    ):
        super().__init__(parent, width=width, height=height, bg=parent_bg, highlightthickness=0, bd=0, cursor="hand2")
        self._text = text
        self._command = command
        self._btn_w = width
        self._btn_h = height
        self._btn_r = radius
        self._bg_key = bg_key
        self._hover_key = hover_key
        self._fg_color = fg_color
        self._border_key = border_key
        self._disabled = False
        self._hovered = False

        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<Button-1>", self._on_click)
        self.redraw()

    def set_disabled(self, disabled: bool):
        self._disabled = disabled
        self.configure(cursor="arrow" if disabled else "hand2")
        self.redraw()

    def _on_enter(self, _e):
        if not self._disabled:
            self._hovered = True
            self.redraw()

    def _on_leave(self, _e):
        self._hovered = False
        self.redraw()

    def _on_click(self, _e):
        if not self._disabled and self._command:
            self._command()

    def redraw(self):
        self.delete("all")
        t = DARK
        if self._disabled:
            fill = t["soft"]
            outline = t["border"]
            fg = t["dim"]
        else:
            fill = t[self._hover_key] if self._hovered else t[self._bg_key]
            outline = t[self._border_key] if self._border_key else ""
            fg = self._fg_color
        _round_rect(self, 1, 1, self._btn_w - 1, self._btn_h - 1, self._btn_r, fill=fill, outline=outline, width=1 if outline else 0)
        self.create_text(self._btn_w // 2, self._btn_h // 2, text=self._text, fill=fg, font=("Segoe UI", 9, "bold"))


class TS1StatusPill(tk.Canvas):
    """Rounded status badge for the TS1 header bar."""

    def __init__(self, parent, text: str = "Ready", bg_color: str = DARK["green"], parent_bg: str = DARK["topbar"]):
        super().__init__(parent, width=152, height=32, bg=parent_bg, highlightthickness=0, bd=0)
        self._text = text
        self._bg_color = bg_color
        self.redraw()

    def set_status(self, text: str, bg_color: str):
        self._text = text
        self._bg_color = bg_color
        # Auto-size pill cleanly for longer COM port strings
        w = max(124, len(text) * 8 + 30)
        self.configure(width=w)
        self.redraw(w)

    def redraw(self, width: int | None = None):
        self.delete("all")
        w = width if width is not None else int(self["width"])
        h = int(self["height"])
        _round_rect(self, 1, 1, w - 1, h - 1, 10, fill=self._bg_color, outline="")
        self.create_text(w // 2, h // 2, text=self._text, fill="#FFFFFF", font=("Segoe UI", 9, "bold"))


class TS1ActionTile(tk.Canvas):
    """Tactile TS1 Dark UI Home action card with rounded-square icon tile."""

    def __init__(self, parent, icon_kind: str, step_badge: str, title: str, subtitle: str, color_key: str, command):
        super().__init__(parent, width=220, height=148, bg=DARK["bg"], highlightthickness=0, bd=0, cursor="hand2")
        self.icon_kind = icon_kind
        self.step_badge = step_badge
        self.title = title
        self.subtitle = subtitle
        self.color_key = color_key
        self.command = command
        self.disabled = False
        self.hovered = False

        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<Button-1>", self._on_click)
        self.bind("<Configure>", lambda _e: self.redraw())

    def set_disabled(self, disabled: bool):
        self.disabled = disabled
        self.configure(cursor="arrow" if disabled else "hand2")
        self.redraw()

    def _on_enter(self, _e):
        if not self.disabled:
            self.hovered = True
            self.redraw()

    def _on_leave(self, _e):
        self.hovered = False
        self.redraw()

    def _on_click(self, _e):
        if not self.disabled and self.command:
            self.command()

    def redraw(self):
        self.delete("all")
        w = max(self.winfo_width(), 200)
        h = max(self.winfo_height(), 144)
        t = DARK

        accent = t[self.color_key]
        if self.disabled:
            accent = t["border"]
        elif self.hovered:
            accent = t.get(self.color_key + "_hi", accent)

        card_bg = t["tile_hover"] if (self.hovered and not self.disabled) else t["card"]
        bd_col = accent if (self.hovered and not self.disabled) else t["border"]

        _round_rect(self, 2, 2, w - 2, h - 2, 14, fill=card_bg, outline=bd_col, width=1.5)

        # Rounded step pill top-left
        pill_w = 72 if len(self.step_badge) > 6 else 56
        _round_rect(self, 12, 11, 12 + pill_w, 31, 8, fill=t["soft"], outline="")
        self.create_text(12 + pill_w // 2, 21, text=self.step_badge, fill=t["dim"], font=("Segoe UI", 8, "bold"))

        # Rounded-square icon badge (matches TS1 topbar badge, no round circles)
        cx, cy, half = w // 2, 58, 27
        _round_rect(self, cx - half, cy - half, cx + half, cy + half, 13, fill=accent, outline="")

        if self.icon_kind == "backup":
            # Download arrow into tray (Backup 8 MB Flash)
            self.create_line(cx, cy - 12, cx, cy + 4, fill="#FFFFFF", width=3, capstyle="round")
            self.create_polygon(cx - 8, cy + 1, cx + 8, cy + 1, cx, cy + 10, fill="#FFFFFF")
            self.create_line(cx - 11, cy + 13, cx + 11, cy + 13, fill="#FFFFFF", width=3, capstyle="round")
        elif self.icon_kind == "flash":
            # Crisp lightning bolt (Flash Firmware)
            self.create_polygon(
                cx + 2, cy - 14, cx - 10, cy + 1, cx - 1, cy + 1,
                cx - 3, cy + 14, cx + 10, cy - 1, cx + 1, cy - 1,
                fill="#FFFFFF", outline=""
            )
        elif self.icon_kind == "restore":
            # Restore / reset arrow
            self.create_arc(cx - 11, cy - 11, cx + 11, cy + 11, start=40, extent=275, style="arc", outline="#FFFFFF", width=3)
            self.create_polygon(cx - 13, cy - 10, cx - 2, cy - 12, cx - 7, cy - 1, fill="#FFFFFF")

        self.create_text(
            cx, 106, text=self.title,
            fill=t["dim"] if self.disabled else t["ink"],
            font=("Segoe UI", 11, "bold"),
        )
        self.create_text(
            cx, 126, text=self.subtitle,
            fill=t["dim"],
            font=("Segoe UI", 9),
        )


class TS1FlasherApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(APP_TITLE)
        self.geometry("820x700")
        self.minsize(760, 650)
        self.configure(bg=DARK["bg"])

        for ic in [resource_dir() / "lightbridge.ico", resource_dir().parent.parent / "assets" / "lightbridge.ico"]:
            if ic.exists():
                try:
                    self.iconbitmap(str(ic))
                    break
                except Exception:
                    pass

        self.busy = False
        self.user_picked_bin = False
        self._prog_chunk = None  # (idx, total) when running chunked 8 MB backup
        self.port_var = tk.StringVar()
        self.custom_bin_var = tk.StringVar(value="Bundled LightBridge TS1 Firmware")
        self.merged_bin, self.boot_bin, self.part_bin, self.app_bin = find_bundled_bins()

        self._configure_ttk()
        self._build_ui()
        self.refresh_ports()

    def _configure_ttk(self):
        t = DARK
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure(
            "Horizontal.TProgressbar",
            troughcolor=t["soft"],
            background=t["blue"],
            bordercolor=t["border"],
            lightcolor=t["blue"],
            darkcolor=t["blue"],
            thickness=10,
        )
        style.configure(
            "TS1.TCombobox",
            fieldbackground=t["soft"],
            background=t["soft"],
            foreground=t["ink"],
            arrowcolor=t["ink"],
            bordercolor=t["border"],
            lightcolor=t["border"],
            darkcolor=t["border"],
            padding=6,
        )
        style.map(
            "TS1.TCombobox",
            fieldbackground=[("readonly", t["soft"])],
            foreground=[("readonly", t["ink"])],
            selectbackground=[("readonly", t["soft"])],
            selectforeground=[("readonly", t["ink"])],
        )
        style.configure(
            "TS1.Vertical.TScrollbar",
            background=t["soft"],
            troughcolor=t["con_bg"],
            bordercolor=t["con_bg"],
            arrowcolor=t["dim"],
            lightcolor=t["soft"],
            darkcolor=t["soft"],
        )
        style.map(
            "TS1.Vertical.TScrollbar",
            background=[("active", t["border"])],
        )
        self.option_add("*TCombobox*Listbox.background", t["card"])
        self.option_add("*TCombobox*Listbox.foreground", t["ink"])
        self.option_add("*TCombobox*Listbox.selectBackground", t["blue"])
        self.option_add("*TCombobox*Listbox.selectForeground", "#FFFFFF")

    def _build_ui(self):
        t = DARK

        # ---- 1. TS1 Dark Header Bar (auto-height so descenders never clip at any DPI) ----
        topbar = tk.Frame(self, bg=t["topbar"], padx=18, pady=12)
        topbar.pack(fill="x")

        brand_wrap = tk.Frame(topbar, bg=t["topbar"])
        brand_wrap.pack(side="left")

        badge = tk.Canvas(brand_wrap, width=40, height=40, bg=t["topbar"], highlightthickness=0, bd=0)
        badge.pack(side="left", padx=(0, 12), pady=2)
        _round_rect(badge, 1, 1, 39, 39, 11, fill=t["blue"], outline="")
        badge.create_text(20, 20, text="S", fill="#FFFFFF", font=("Segoe UI", 16, "bold"))

        title_col = tk.Frame(brand_wrap, bg=t["topbar"])
        title_col.pack(side="left")
        tk.Label(title_col, text="SCULPFUN TS1", bg=t["topbar"], fg="#FFFFFF", font=("Segoe UI", 12, "bold")).pack(anchor="w")
        tk.Label(
            title_col,
            text="LightBridge TS1  ·  Custom Firmware Flasher & Backup",
            bg=t["topbar"], fg=t["dim"], font=("Segoe UI", 9),
        ).pack(anchor="w", pady=(2, 1))

        right_bar = tk.Frame(topbar, bg=t["topbar"])
        right_bar.pack(side="right")
        self.pill_status = TS1StatusPill(right_bar, text="Ready", bg_color=t["green"], parent_bg=t["topbar"])
        self.pill_status.pack(side="right", pady=4)

        # Subtle divider under top bar
        tk.Frame(self, bg=t["border"], height=1).pack(fill="x")

        # ---- Main Container ----
        body = tk.Frame(self, bg=t["bg"], padx=18, pady=14)
        body.pack(fill="both", expand=True)

        # ---- 2. Device & Image Card ----
        dev_card = tk.Frame(body, bg=t["card"], highlightbackground=t["border"], highlightthickness=1, padx=14, pady=12)
        dev_card.pack(fill="x", pady=(0, 12))

        r1 = tk.Frame(dev_card, bg=t["card"])
        r1.pack(fill="x", pady=(0, 10))
        tk.Label(r1, text="TS1 USB-C Port", bg=t["card"], fg=t["ink"], font=("Segoe UI", 10, "bold"), width=15, anchor="w").pack(side="left")
        self.port_combo = ttk.Combobox(r1, textvariable=self.port_var, state="readonly", style="TS1.TCombobox", width=44)
        self.port_combo.pack(side="left", fill="x", expand=True, padx=(4, 10))
        self.btn_refresh = TS1RoundedButton(
            r1, text="Refresh", command=self.refresh_ports,
            width=126, height=34, radius=10,
            bg_key="blue", hover_key="blue_hi", fg_color="#FFFFFF", parent_bg=t["card"],
        )
        self.btn_refresh.pack(side="right")

        r2 = tk.Frame(dev_card, bg=t["card"])
        r2.pack(fill="x")
        tk.Label(r2, text="Firmware Image", bg=t["card"], fg=t["ink"], font=("Segoe UI", 10, "bold"), width=15, anchor="w").pack(side="left")
        tk.Label(r2, textvariable=self.custom_bin_var, bg=t["card"], fg=t["con_tx"], font=("Segoe UI", 10), anchor="w").pack(side="left", fill="x", expand=True, padx=(4, 10))
        self.btn_browse = TS1RoundedButton(
            r2, text="Choose .bin...", command=self.pick_custom_bin,
            width=126, height=34, radius=10,
            bg_key="soft", hover_key="soft_hi", fg_color=t["ink"], border_key="border", parent_bg=t["card"],
        )
        self.btn_browse.pack(side="right")

        # ---- 3. Three TS1 Dark Home-Style Rounded-Square Icon Action Tiles ----
        tiles_row = tk.Frame(body, bg=t["bg"])
        tiles_row.pack(fill="x", pady=(0, 12))

        self.tile_backup = TS1ActionTile(
            tiles_row, "backup", "STEP 1", "Backup Factory",
            "Save 8 MB stock flash first", "blue", self.start_backup
        )
        self.tile_backup.pack(side="left", fill="x", expand=True, padx=(0, 8))

        self.tile_flash = TS1ActionTile(
            tiles_row, "flash", "STEP 2", "Flash Firmware",
            "Install LightBridge TS1", "green", self.start_flash
        )
        self.tile_flash.pack(side="left", fill="x", expand=True, padx=4)

        self.tile_restore = TS1ActionTile(
            tiles_row, "restore", "RESTORE", "Restore Stock",
            "Flash saved 8 MB backup", "orange", self.start_restore
        )
        self.tile_restore.pack(side="left", fill="x", expand=True, padx=(8, 0))

        # ---- 4. Safety Notice Card ----
        warn_card = tk.Frame(body, bg=t["warn_bg"], highlightbackground=t["warn_bd"], highlightthickness=1, padx=12, pady=8)
        warn_card.pack(fill="x", pady=(0, 10))
        self.lbl_warn = tk.Label(
            warn_card,
            text=(
                "UNOFFICIAL FIRMWARE NOTICE  ·  For Sculpfun TS1 (Screen V1.1, ESP32-WROOM-32U 8 MB) only. "
                "Voids warranty; always run Step 1 Backup before flashing, unplug the laser machine during flashing, "
                "and never modify STM32 firmware."
            ),
            bg=t["warn_bg"], fg=t["warn_fg"], font=("Segoe UI", 9),
            justify="left", wraplength=750,
        )
        self.lbl_warn.pack(anchor="w", fill="x")
        warn_card.bind("<Configure>", lambda e: self.lbl_warn.configure(wraplength=max(420, e.width - 28)))

        # ---- 5. Progress Bar & Console Card ----
        con_card = tk.Frame(body, bg=t["card"], highlightbackground=t["border"], highlightthickness=1, padx=12, pady=10)
        con_card.pack(fill="both", expand=True)

        p_head = tk.Frame(con_card, bg=t["card"])
        p_head.pack(fill="x", pady=(0, 6))
        tk.Label(p_head, text="Flasher Console", bg=t["card"], fg=t["ink"], font=("Segoe UI", 10, "bold")).pack(side="left")
        self.lbl_prog_pct = tk.Label(p_head, text="Ready", bg=t["card"], fg=t["orange"], font=("Segoe UI", 9, "bold"))
        self.lbl_prog_pct.pack(side="right")

        self.pbar = ttk.Progressbar(con_card, mode="determinate", maximum=100, value=0)
        self.pbar.pack(fill="x", pady=(0, 8))

        log_wrap = tk.Frame(con_card, bg=t["con_bg"], bd=0)
        log_wrap.pack(fill="both", expand=True)
        self.log_text = tk.Text(
            log_wrap, bg=t["con_bg"], fg=t["con_fg"], insertbackground=t["con_fg"],
            font=("Consolas", 9), relief="flat", wrap="word", state="disabled", padx=10, pady=8, height=10
        )
        self.log_text.tag_configure("ok", foreground=t["con_ok"])
        self.log_text.tag_configure("err", foreground=t["con_err"])
        self.log_text.tag_configure("tx", foreground=t["con_tx"])

        sb = ttk.Scrollbar(log_wrap, command=self.log_text.yview, style="TS1.Vertical.TScrollbar")
        self.log_text.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.log_text.pack(side="left", fill="both", expand=True)

        self.log("LightBridge TS1 Flasher initialized (Backup: 115200 safe / Flash: 230400, ESP32 only).", "tx")
        if self.boot_bin and self.part_bin and self.app_bin:
            self.log(f"Bundled firmware image ready ({self.app_bin.stat().st_size // 1024} KB — preserves saved Wi-Fi settings)", "ok")
        elif self.merged_bin:
            self.log(f"Bundled firmware image ready ({self.merged_bin.stat().st_size // 1024} KB)", "ok")
        else:
            self.log("No bundled .bin detected — click 'Choose .bin...' to select a firmware file.", "err")

    def _update_status_pill(self, text: str, kind: str = "ok"):
        bg = DARK["green"] if kind == "ok" else (DARK["orange"] if kind == "warn" else DARK["red"])
        self.pill_status.set_status(text, bg)

    def log(self, msg: str, tag: str | None = None):
        def _append():
            m = re.search(r"(\d+(?:\.\d+)?)\s*%", msg)
            if m:
                try:
                    pct = max(0.0, min(100.0, float(m.group(1))))
                    if self._prog_chunk is not None:
                        cidx, ctot = self._prog_chunk
                        overall = max(0.0, min(100.0, ((cidx + pct / 100.0) / float(ctot)) * 100.0))
                        lbl_txt = f"Part {cidx + 1}/{ctot} · {overall:.0f}%"
                    else:
                        overall = pct
                        lbl_txt = f"{overall:.0f}%"
                    if self.pbar["mode"] != "determinate":
                        self.pbar.stop()
                        self.pbar.configure(mode="determinate")
                    self.pbar["value"] = overall
                    self.lbl_prog_pct.configure(text=lbl_txt)
                except Exception:
                    pass

            use_tag = tag
            low = msg.lower()
            if use_tag is None:
                if "verified" in low or "complete" in low or "hard resetting" in low:
                    use_tag = "ok"
                elif "error" in low or "failed" in low or "fatal" in low:
                    use_tag = "err"
                elif msg.startswith(">>>"):
                    use_tag = "tx"

            self.log_text.configure(state="normal")
            if use_tag:
                self.log_text.insert("end", msg + "\n", use_tag)
            else:
                self.log_text.insert("end", msg + "\n")
            self.log_text.see("end")
            self.log_text.configure(state="disabled")
        self.after(0, _append)

    def set_busy(self, busy: bool, status: str, ok_state: bool = True):
        self.busy = busy

        def _upd():
            self.btn_refresh.set_disabled(busy)
            self.btn_browse.set_disabled(busy)
            for tile in (self.tile_backup, self.tile_flash, self.tile_restore):
                tile.set_disabled(busy)
            if busy:
                self._update_status_pill(status, "warn")
                self.lbl_prog_pct.configure(text=status)
                self.pbar.configure(mode="indeterminate")
                self.pbar.start(12)
            else:
                self.pbar.stop()
                self.pbar.configure(mode="determinate")
                self.pbar["value"] = 100 if ok_state else 0
                self._update_status_pill("Done" if ok_state else "Error", "ok" if ok_state else "err")
                self.lbl_prog_pct.configure(text=status)
        self.after(0, _upd)

    def refresh_ports(self):
        ports = list(serial.tools.list_ports.comports())
        items = []
        ch340_idx = -1
        for i, p in enumerate(ports):
            label = f"{p.device} — {p.description}"
            items.append(label)
            desc = (p.description or "").upper()
            if "CH340" in desc or "USB-SERIAL" in desc or (p.vid == 0x1A86):
                ch340_idx = i
        self.port_combo["values"] = items
        if items:
            self.port_combo.current(ch340_idx if ch340_idx >= 0 else 0)
            if ch340_idx >= 0:
                self._update_status_pill(f"TS1 Ready ({ports[ch340_idx].device})", "ok")
            else:
                self._update_status_pill("Port Found", "ok")
        else:
            self.port_var.set("")
            self._update_status_pill("No TS1 USB", "warn")
            self.log("No serial ports found. Install the CH340 USB driver and connect TS1 via USB-C.", "err")

    def selected_port(self) -> str | None:
        val = self.port_var.get().strip()
        if not val:
            messagebox.showwarning("No COM Port", "Connect your Sculpfun TS1 via USB-C and click Refresh.")
            return None
        return val.split("—")[0].strip()

    def pick_custom_bin(self):
        path = filedialog.askopenfilename(
            title="Select LightBridge TS1 Merged Firmware (.bin)",
            filetypes=[("ESP32 Firmware Binary", "*.bin"), ("All Files", "*.*")],
        )
        if path:
            self.merged_bin = Path(path)
            self.user_picked_bin = True
            self.custom_bin_var.set(self.merged_bin.name)
            self.log(f"Selected firmware binary: {self.merged_bin}", "tx")

    def _exec_esptool_once(self, args: list[str]) -> tuple[bool, str]:
        import esptool
        redirect = _StreamRedirect(self.log)
        old_out, old_err = sys.stdout, sys.stderr
        try:
            sys.stdout = redirect
            sys.stderr = redirect
            esptool.main(args)
            redirect.flush()
            return True, ""
        except SystemExit as ex:
            redirect.flush()
            if ex.code in (0, None):
                return True, ""
            return False, f"exit code {ex.code}"
        except Exception as ex:
            redirect.flush()
            return False, str(ex)
        finally:
            sys.stdout = old_out
            sys.stderr = old_err

    def _run_esptool(self, args: list[str], label: str, on_ok: str, fallback_115200: bool = True):
        self._prog_chunk = None
        self.set_busy(True, label)
        self.log(f"\n>>> esptool {' '.join(args)}", "tx")

        def _worker():
            ok, err = self._exec_esptool_once(args)
            if not ok and fallback_115200 and "--baud" in args:
                bi = args.index("--baud") + 1
                if bi < len(args) and args[bi] != BACKUP_BAUD:
                    self.log(f"ERROR: {label} failed at {args[bi]} baud ({err}) — retrying safely at {BACKUP_BAUD} baud...", "err")
                    retry_args = list(args)
                    retry_args[bi] = BACKUP_BAUD
                    self.log(f"\n>>> esptool {' '.join(retry_args)}", "tx")
                    ok, err = self._exec_esptool_once(retry_args)
            if ok:
                self.set_busy(False, "Complete", True)
                self.after(0, lambda: messagebox.showinfo("Success", on_ok))
            else:
                msg = f"{label} failed: {err}. Check USB-C cable, CH340 driver, and close other serial apps."
                self.log("ERROR: " + msg, "err")
                self.set_busy(False, "Failed", False)
                self.after(0, lambda: messagebox.showerror("Error", msg))

        threading.Thread(target=_worker, daemon=True).start()

    def start_backup(self):
        if self.busy:
            return
        port = self.selected_port()
        if not port:
            return
        save_path = filedialog.asksaveasfilename(
            title="Save 8 MB Flash Backup",
            initialfile="ts1_factory_8mb_backup.bin",
            defaultextension=".bin",
            filetypes=[("ESP32 Flash Backup", "*.bin")],
        )
        if not save_path:
            return

        self.set_busy(True, "Backing up...")
        self.log(
            f"Starting safe 8 MB flash backup in 8 x 1 MB chunks at {BACKUP_BAUD} baud "
            "(auto-retries on CH340 USB glitches). Do NOT unplug USB-C!",
            "tx",
        )

        def _backup_worker():
            chunk_size = 0x100000  # 1 MB per chunk (8 MB total)
            total_chunks = 8
            part_files: list[Path] = []
            dst = Path(save_path)
            try:
                for idx in range(total_chunks):
                    offset = idx * chunk_size
                    part = dst.with_name(f"{dst.name}.part{idx}")
                    part_files.append(part)
                    self._prog_chunk = (idx, total_chunks)
                    after_mode = "hard-reset" if idx == (total_chunks - 1) else "no-reset"
                    chunk_ok = False
                    last_err = ""
                    for attempt in range(1, 4):
                        self.log(
                            f"\n>>> Backup chunk {idx + 1}/{total_chunks} "
                            f"(0x{offset:06X}..0x{offset + chunk_size:06X}, attempt {attempt}/3)...",
                            "tx",
                        )
                        args = [
                            "--chip", "esp32", "--port", port, "--baud", BACKUP_BAUD,
                            "--after", after_mode,
                            "read-flash", hex(offset), hex(chunk_size), str(part),
                        ]
                        ok, err = self._exec_esptool_once(args)
                        if ok and part.exists() and part.stat().st_size == chunk_size:
                            chunk_ok = True
                            self.log(f"Chunk {idx + 1}/{total_chunks} verified (1024 KB).", "ok")
                            break
                        last_err = err or "incomplete chunk size"
                        self.log(f"Chunk {idx + 1}/{total_chunks} glitch ({last_err}) — retrying...", "err")
                    if not chunk_ok:
                        raise RuntimeError(f"Chunk {idx + 1}/{total_chunks} failed after 3 attempts: {last_err}")

                # Stitch all 8 verified 1 MB chunks into the final exact 8,388,608-byte .bin
                with open(dst, "wb") as out_f:
                    for part in part_files:
                        with open(part, "rb") as in_f:
                            out_f.write(in_f.read())

                final_sz = dst.stat().st_size
                if final_sz != chunk_size * total_chunks:
                    raise RuntimeError(f"Unexpected final backup size: {final_sz} bytes")

                self._prog_chunk = None
                self.log(f"8 MB backup complete & verified ({final_sz:,} bytes): {dst}", "ok")
                self.set_busy(False, "Complete", True)
                self.after(0, lambda: messagebox.showinfo("Success", f"8 MB flash backup saved & verified:\n{save_path}"))
            except Exception as ex:
                self._prog_chunk = None
                msg = f"Backup failed: {ex}"
                self.log("ERROR: " + msg, "err")
                self.set_busy(False, "Failed", False)
                self.after(0, lambda: messagebox.showerror("Error", msg))
            finally:
                for part in part_files:
                    try:
                        if part.exists():
                            part.unlink()
                    except Exception:
                        pass

        threading.Thread(target=_backup_worker, daemon=True).start()

    def start_flash(self):
        if self.busy:
            return
        port = self.selected_port()
        if not port:
            return
        if not self.merged_bin and not (self.boot_bin and self.part_bin and self.app_bin):
            messagebox.showwarning("No Firmware", "Click 'Choose .bin...' to select a LightBridge TS1 firmware .bin file.")
            return

        ok = messagebox.askyesno(
            "Confirm Custom Firmware Flash",
            "Before flashing LightBridge TS1 custom firmware:\n\n"
            "• Confirm your board is Sculpfun TS1 ('Sculpfun Screen V1.1', ESP32-WROOM-32U 8 MB).\n"
            "• Confirm you already saved your 8 MB factory backup (Step 1).\n"
            "• Confirm your laser machine is unplugged / powered OFF.\n"
            "• Unofficial firmware voids warranty and is used at your own risk.\n\n"
            f"Flash LightBridge TS1 firmware to {port} now?",
        )
        if not ok:
            return

        if not self.user_picked_bin and self.boot_bin and self.part_bin and self.app_bin:
            # Split flash preserves NVS (0x9000) so upgrading never erases saved Wi-Fi credentials!
            args = [
                "--chip", "esp32", "--port", port, "--baud", FLASH_BAUD,
                "write-flash",
                "0x1000", str(self.boot_bin),
                "0x8000", str(self.part_bin),
                "0x10000", str(self.app_bin),
            ]
        elif self.merged_bin and self.merged_bin.exists():
            args = [
                "--chip", "esp32", "--port", port, "--baud", FLASH_BAUD,
                "write-flash", "--flash-mode", "dio", "--flash-size", "8MB",
                "0x0", str(self.merged_bin),
            ]
        else:
            args = [
                "--chip", "esp32", "--port", port, "--baud", FLASH_BAUD,
                "write-flash",
                "0x1000", str(self.boot_bin),
                "0x8000", str(self.part_bin),
                "0x10000", str(self.app_bin),
            ]
        self._run_esptool(
            args,
            "Flashing...",
            "LightBridge TS1 firmware flashed and verified!\nYour TS1 is rebooting into the new UI.",
        )

    def start_restore(self):
        if self.busy:
            return
        port = self.selected_port()
        if not port:
            return
        bin_path = filedialog.askopenfilename(
            title="Select Saved 8 MB Factory Flash Backup (.bin)",
            filetypes=[("ESP32 Factory Backup", "*.bin"), ("All Files", "*.*")],
        )
        if not bin_path:
            return
        sz = os.path.getsize(bin_path)
        if sz < 4 * 1024 * 1024:
            if not messagebox.askyesno(
                "Unusual Backup Size",
                f"The selected file is {sz // 1024} KB (a full TS1 factory dump is 8,192 KB).\n"
                "Flash it starting at 0x0 anyway?",
            ):
                return
        if not messagebox.askyesno(
            "Confirm Factory Restore",
            f"Restore full flash image:\n{bin_path}\nto {port} starting at 0x0?\n\nDo NOT unplug USB-C until finished (~5 min).",
        ):
            return
        args = ["--chip", "esp32", "--port", port, "--baud", FLASH_BAUD, "write-flash", "0x0", bin_path]
        self._run_esptool(args, "Restoring...", "Factory firmware restored cleanly! Your TS1 is rebooting.")


if __name__ == "__main__":
    app = TS1FlasherApp()
    app.mainloop()
