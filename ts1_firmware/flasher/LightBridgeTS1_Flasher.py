"""
LightBridge TS1 — Open-Source Firmware Flasher & Factory Backup Tool
For Sculpfun TS1 ("Sculpfun Screen V1.1", ESP32-WROOM-32U 8 MB).

Features:
  1. One-click 8 MB Factory Flash Backup (read_flash 0x0 0x800000) before flashing
  2. One-click Flash of LightBridge TS1 v2.5.2 (ESP32 only — never touches STM32!)
  3. One-click Restore of a saved 8 MB factory backup .bin
  4. Auditable, zero-telemetry Python using official esptool + pyserial.
"""

from __future__ import annotations

import os
import sys
import io
import time
import threading
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from pathlib import Path

import serial.tools.list_ports

APP_TITLE = "LightBridge TS1 Flasher & Backup Tool"
FW_VERSION = "2.5.2"
BAUD_RATE = "230400"


def resource_dir() -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)
    return Path(__file__).resolve().parent


def find_bundled_bins() -> tuple[Path | None, Path | None, Path | None, Path | None]:
    """Return (merged_bin, bootloader_bin, partitions_bin, app_bin) if present."""
    base = resource_dir()
    candidates = [
        base / "firmware",
        base.parent / "build",
        base,
    ]
    merged = boot = part = app = None
    for d in candidates:
        if not d.exists():
            continue
        if merged is None and (d / f"LightBridgeTS1_v{FW_VERSION}_merged.bin").exists():
            merged = d / f"LightBridgeTS1_v{FW_VERSION}_merged.bin"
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


class TS1FlasherApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(f"{APP_TITLE} — v{FW_VERSION}")
        self.geometry("700x560")
        self.minsize(640, 520)
        self.configure(bg="#1E222A")

        # Try setting bundled icon
        for ic in [resource_dir() / "lightbridge.ico", resource_dir().parent.parent / "assets" / "lightbridge.ico"]:
            if ic.exists():
                try:
                    self.iconbitmap(str(ic))
                    break
                except Exception:
                    pass

        self.busy = False
        self.port_var = tk.StringVar()
        self.custom_bin_var = tk.StringVar(value="(Bundled LightBridge TS1 v" + FW_VERSION + ")")
        self.merged_bin, self.boot_bin, self.part_bin, self.app_bin = find_bundled_bins()

        self._build_ui()
        self.refresh_ports()

    def _build_ui(self):
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure("TFrame", background="#1E222A")
        style.configure("Card.TFrame", background="#282E38")
        style.configure("TLabel", background="#1E222A", foreground="#ECEFF4", font=("Segoe UI", 10))
        style.configure("Card.TLabel", background="#282E38", foreground="#ECEFF4", font=("Segoe UI", 10))
        style.configure("Dim.TLabel", background="#282E38", foreground="#9EA8B8", font=("Segoe UI", 9))
        style.configure("Warn.TLabel", background="#3B2B1E", foreground="#F7C27D", font=("Segoe UI", 9))
        style.configure("Title.TLabel", background="#1E222A", foreground="#FFFFFF", font=("Segoe UI", 15, "bold"))
        style.configure("Sub.TLabel", background="#1E222A", foreground="#9EA8B8", font=("Segoe UI", 9))

        top = ttk.Frame(self, padding=(16, 14, 16, 8))
        top.pack(fill="x")
        ttk.Label(top, text=f"LightBridge TS1 Flasher  v{FW_VERSION}", style="Title.TLabel").pack(anchor="w")
        ttk.Label(
            top,
            text="Unofficial open-source firmware installer & 8 MB factory backup tool for Sculpfun TS1 (Screen V1.1, ESP32-WROOM-32U)",
            style="Sub.TLabel",
        ).pack(anchor="w", pady=(2, 0))

        # Safety / Risk banner
        warn_box = tk.Frame(self, bg="#3B2B1E", highlightbackground="#D9822B", highlightthickness=1, padx=12, pady=8)
        warn_box.pack(fill="x", padx=16, pady=(4, 10))
        tk.Label(
            warn_box,
            text=(
                "UNOFFICIAL FIRMWARE NOTICE: Flashing custom firmware voids manufacturer warranty and is done at your own risk.\n"
                "Always click '1. Backup Factory 8 MB Flash' FIRST so you can restore stock firmware anytime. "
                "Power TS1 via USB-C (and 12V if needed), unplug the laser during flashing, and NEVER modify STM32 firmware."
            ),
            bg="#3B2B1E",
            fg="#FAD199",
            font=("Segoe UI", 9),
            justify="left",
            wraplength=640,
        ).pack(anchor="w")

        # Port & Firmware Selection Card
        card = tk.Frame(self, bg="#282E38", highlightbackground="#3E4654", highlightthickness=1, padx=14, pady=12)
        card.pack(fill="x", padx=16, pady=(0, 10))

        row1 = tk.Frame(card, bg="#282E38")
        row1.pack(fill="x", pady=(0, 8))
        tk.Label(row1, text="TS1 USB-C Serial Port:", bg="#282E38", fg="#ECEFF4", font=("Segoe UI", 10, "bold")).pack(side="left")
        self.port_combo = ttk.Combobox(row1, textvariable=self.port_var, state="readonly", width=42)
        self.port_combo.pack(side="left", padx=(10, 8))
        self.btn_refresh = tk.Button(
            row1, text="Refresh", command=self.refresh_ports,
            bg="#3C4452", fg="#FFFFFF", activebackground="#4C566A", activeforeground="#FFFFFF",
            relief="flat", padx=12, pady=3, font=("Segoe UI", 9, "bold"), cursor="hand2"
        )
        self.btn_refresh.pack(side="left")

        row2 = tk.Frame(card, bg="#282E38")
        row2.pack(fill="x")
        tk.Label(row2, text="Firmware Image:", bg="#282E38", fg="#ECEFF4", font=("Segoe UI", 10, "bold")).pack(side="left")
        tk.Label(row2, textvariable=self.custom_bin_var, bg="#282E38", fg="#8AB4F8", font=("Segoe UI", 9)).pack(side="left", padx=(10, 8))
        self.btn_browse = tk.Button(
            row2, text="Choose .bin...", command=self.pick_custom_bin,
            bg="#3C4452", fg="#FFFFFF", activebackground="#4C566A", activeforeground="#FFFFFF",
            relief="flat", padx=10, pady=3, font=("Segoe UI", 9), cursor="hand2"
        )
        self.btn_browse.pack(side="right")

        # Action Buttons
        acts = tk.Frame(self, bg="#1E222A")
        acts.pack(fill="x", padx=16, pady=(0, 10))

        self.btn_backup = tk.Button(
            acts, text="1. Backup Factory 8 MB Flash", command=self.start_backup,
            bg="#2C60E0", fg="#FFFFFF", activebackground="#3A6FF0", activeforeground="#FFFFFF",
            relief="flat", padx=14, pady=10, font=("Segoe UI", 10, "bold"), cursor="hand2"
        )
        self.btn_backup.pack(side="left", fill="x", expand=True, padx=(0, 6))

        self.btn_flash = tk.Button(
            acts, text=f"2. Flash LightBridge TS1 v{FW_VERSION}", command=self.start_flash,
            bg="#2E9E5E", fg="#FFFFFF", activebackground="#38B26C", activeforeground="#FFFFFF",
            relief="flat", padx=14, pady=10, font=("Segoe UI", 10, "bold"), cursor="hand2"
        )
        self.btn_flash.pack(side="left", fill="x", expand=True, padx=6)

        self.btn_restore = tk.Button(
            acts, text="3. Restore Factory Backup...", command=self.start_restore,
            bg="#B84B39", fg="#FFFFFF", activebackground="#CF5A46", activeforeground="#FFFFFF",
            relief="flat", padx=14, pady=10, font=("Segoe UI", 10, "bold"), cursor="hand2"
        )
        self.btn_restore.pack(side="left", fill="x", expand=True, padx=(6, 0))

        # Progress bar + status
        pbar_row = tk.Frame(self, bg="#1E222A")
        pbar_row.pack(fill="x", padx=16, pady=(0, 6))
        self.status_lbl = tk.Label(pbar_row, text="Ready. Connect Sculpfun TS1 via USB-C and select CH340 COM port.", bg="#1E222A", fg="#B5C0D0", font=("Segoe UI", 9))
        self.status_lbl.pack(anchor="w")
        self.pbar = ttk.Progressbar(pbar_row, mode="indeterminate")
        self.pbar.pack(fill="x", pady=(4, 0))

        # Log Console
        log_frame = tk.Frame(self, bg="#14171D", highlightbackground="#3E4654", highlightthickness=1)
        log_frame.pack(fill="both", expand=True, padx=16, pady=(2, 14))
        self.log_text = tk.Text(
            log_frame, bg="#14171D", fg="#D8DEE9", insertbackground="#FFFFFF",
            font=("Consolas", 9), relief="flat", wrap="word", state="disabled", padx=8, pady=8
        )
        sb = ttk.Scrollbar(log_frame, command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.log_text.pack(side="left", fill="both", expand=True)

        self.log("LightBridge TS1 Flasher ready.")
        if self.merged_bin:
            self.log(f"Bundled firmware detected: {self.merged_bin.name} ({self.merged_bin.stat().st_size // 1024} KB)")
        elif self.boot_bin and self.part_bin and self.app_bin:
            self.log(f"Split firmware detected: {self.app_bin.name} ({self.app_bin.stat().st_size // 1024} KB)")
        else:
            self.log("No bundled firmware binary found — click 'Choose .bin...' to select a firmware .bin file.")

    def log(self, msg: str):
        def _append():
            self.log_text.configure(state="normal")
            self.log_text.insert("end", msg + "\n")
            self.log_text.see("end")
            self.log_text.configure(state="disabled")
        self.after(0, _append)

    def set_busy(self, busy: bool, status: str):
        self.busy = busy
        def _upd():
            st = "disabled" if busy else "normal"
            for b in (self.btn_backup, self.btn_flash, self.btn_restore, self.btn_refresh, self.btn_browse):
                b.configure(state=st)
            self.status_lbl.configure(text=status)
            if busy:
                self.pbar.start(12)
            else:
                self.pbar.stop()
        self.after(0, _upd)

    def refresh_ports(self):
        ports = list(serial.tools.list_ports.comports())
        items = []
        ch340_idx = 0
        for i, p in enumerate(ports):
            label = f"{p.device} — {p.description}"
            items.append(label)
            desc = (p.description or "").upper()
            if "CH340" in desc or "USB-SERIAL" in desc or (p.vid == 0x1A86):
                ch340_idx = i
        self.port_combo["values"] = items
        if items:
            self.port_combo.current(ch340_idx)
        else:
            self.port_var.set("")
            self.log("No serial ports found. Install the CH340 USB driver and connect TS1 via USB-C.")

    def selected_port(self) -> str | None:
        val = self.port_var.get().strip()
        if not val:
            messagebox.showwarning("No COM Port", "Please connect your Sculpfun TS1 via USB-C and select its CH340 COM port.")
            return None
        return val.split("—")[0].strip()

    def pick_custom_bin(self):
        path = filedialog.askopenfilename(
            title="Select LightBridge TS1 Merged Firmware (.bin)",
            filetypes=[("ESP32 Firmware Binary", "*.bin"), ("All Files", "*.*")],
        )
        if path:
            self.merged_bin = Path(path)
            self.custom_bin_var.set(self.merged_bin.name)
            self.log(f"Selected firmware binary: {self.merged_bin}")

    def _run_esptool(self, args: list[str], label: str, on_ok: str):
        self.set_busy(True, f"{label}...")
        self.log(f"\n>>> esptool {' '.join(args)}")

        def _worker():
            import esptool
            redirect = _StreamRedirect(self.log)
            old_out, old_err = sys.stdout, sys.stderr
            try:
                sys.stdout = redirect
                sys.stderr = redirect
                esptool.main(args)
                redirect.flush()
                self.set_busy(False, on_ok)
                self.after(0, lambda: messagebox.showinfo("Success", on_ok))
            except SystemExit as ex:
                redirect.flush()
                if ex.code in (0, None):
                    self.set_busy(False, on_ok)
                    self.after(0, lambda: messagebox.showinfo("Success", on_ok))
                else:
                    msg = f"{label} failed (exit code {ex.code}). Check USB-C cable, CH340 driver, and 12V power."
                    self.set_busy(False, msg)
                    self.after(0, lambda: messagebox.showerror("Error", msg))
            except Exception as ex:
                redirect.flush()
                msg = f"{label} failed: {ex}"
                self.log("ERROR: " + msg)
                self.set_busy(False, msg)
                self.after(0, lambda: messagebox.showerror("Error", msg))
            finally:
                sys.stdout = old_out
                sys.stderr = old_err

        threading.Thread(target=_worker, daemon=True).start()

    def start_backup(self):
        if self.busy:
            return
        port = self.selected_port()
        if not port:
            return
        save_path = filedialog.asksaveasfilename(
            title="Save 8 MB Factory Flash Backup",
            initialfile="ts1_factory_8mb_backup.bin",
            defaultextension=".bin",
            filetypes=[("ESP32 Flash Backup", "*.bin")],
        )
        if not save_path:
            return
        self.log("Starting full 8 MB factory flash backup (takes ~5 minutes at 230400 baud). Do NOT unplug USB-C!")
        args = ["--chip", "esp32", "--port", port, "--baud", BAUD_RATE, "read-flash", "0x0", "0x800000", save_path]
        self._run_esptool(args, "Backing up 8 MB factory flash", f"Factory 8 MB backup saved to:\n{save_path}")

    def start_flash(self):
        if self.busy:
            return
        port = self.selected_port()
        if not port:
            return

        if not self.merged_bin and not (self.boot_bin and self.part_bin and self.app_bin):
            messagebox.showwarning("No Firmware Selected", "Please click 'Choose .bin...' and select a LightBridge TS1 firmware .bin file.")
            return

        ok = messagebox.askyesno(
            "Confirm Custom Firmware Flash",
            "Before flashing LightBridge TS1 custom firmware:\n\n"
            "• Confirm your board is Sculpfun TS1 ('Sculpfun Screen V1.1', ESP32-WROOM-32U 8 MB).\n"
            "• Confirm you have ALREADY saved an 8 MB factory backup (Step 1).\n"
            "• Confirm your laser machine is unplugged / powered OFF.\n"
            "• Unofficial firmware voids manufacturer warranty and is used at your own risk.\n\n"
            f"Flash LightBridge TS1 v{FW_VERSION} to {port} now?",
        )
        if not ok:
            return

        if self.merged_bin and self.merged_bin.exists():
            # Full merged image starts at 0x0 (contains bootloader@0x1000, partitions@0x8000, app@0x10000)
            args = [
                "--chip", "esp32", "--port", port, "--baud", BAUD_RATE,
                "write-flash", "--flash-mode", "dio", "--flash-size", "8MB",
                "0x0", str(self.merged_bin),
            ]
        else:
            args = [
                "--chip", "esp32", "--port", port, "--baud", BAUD_RATE,
                "write-flash",
                "0x1000", str(self.boot_bin),
                "0x8000", str(self.part_bin),
                "0x10000", str(self.app_bin),
            ]
        self._run_esptool(
            args,
            f"Flashing LightBridge TS1 v{FW_VERSION}",
            f"LightBridge TS1 v{FW_VERSION} flashed and verified successfully!\nYour TS1 is rebooting now.",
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
                "Are you sure you want to flash it starting at 0x0?",
            ):
                return
        if not messagebox.askyesno(
            "Confirm Factory Restore",
            f"Restore full flash image:\n{bin_path}\nto {port} starting at 0x0?\n\nDo NOT unplug USB-C until finished (~5 minutes).",
        ):
            return
        args = ["--chip", "esp32", "--port", port, "--baud", BAUD_RATE, "write-flash", "0x0", bin_path]
        self._run_esptool(args, "Restoring factory backup", "Factory firmware restored successfully! Your TS1 is rebooting.")


if __name__ == "__main__":
    app = TS1FlasherApp()
    app.mainloop()
