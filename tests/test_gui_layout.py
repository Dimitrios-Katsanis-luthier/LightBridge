"""Automated GUI layout, zero-overlap, zero-clipping, resize, and profile tests."""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

import lightbridge.gui as gui_mod
from lightbridge.brand_presets import BRAND_PRESETS, QUICK_PORTS
from lightbridge.config import AppConfig, LaserProfile


def _check_no_overlap_or_clip(widget, errors: list[str], path: str = "root") -> None:
    """Recursively verify sibling widgets do not overlap and stay within parent bounds."""
    children = [c for c in widget.winfo_children() if c.winfo_ismapped()]
    pw = widget.winfo_width()
    ph = widget.winfo_height()

    boxes = []
    for child in children:
        x = child.winfo_x()
        y = child.winfo_y()
        w = child.winfo_width()
        h = child.winfo_height()
        cname = f"{path}/{child.winfo_class()}({child.winfo_name()})"
        if w <= 0 or h <= 0:
            errors.append(f"Zero-sized widget: {cname} ({w}x{h})")
            continue
        # Check parent containment (allow 2px for highlightthickness border)
        if x < -1 or y < -1 or (x + w) > (pw + 2) or (y + h) > (ph + 2):
            errors.append(
                f"Clipped widget {cname}: box=({x},{y},{x+w},{y+h}) parent=({pw}x{ph})"
            )
        boxes.append((cname, x, y, x + w, y + h))
        _check_no_overlap_or_clip(child, errors, cname)

    # Pairwise intersection check among mapped siblings
    for i in range(len(boxes)):
        n1, x1a, y1a, x2a, y2a = boxes[i]
        for j in range(i + 1, len(boxes)):
            n2, x1b, y1b, x2b, y2b = boxes[j]
            ix = min(x2a, x2b) - max(x1a, x1b)
            iy = min(y2a, y2b) - max(y1a, y1b)
            if ix > 1 and iy > 1:
                errors.append(
                    f"Overlap ({ix}x{iy}px) between {n1} {(x1a,y1a,x2a,y2a)} and {n2} {(x1b,y1b,x2b,y2b)}"
                )


class TestGuiLayoutAndControls(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._cfg_path = Path(self._tmp.name) / "config.json"
        self._patch_load = mock.patch.object(
            gui_mod, "load_config", side_effect=lambda: AppConfig()
        )
        self._patch_save = mock.patch.object(gui_mod, "save_config", return_value=self._cfg_path)
        self._patch_load.start()
        self._patch_save.start()
        self.app = gui_mod.LightBridgeApp()
        self.app.update()

    def tearDown(self) -> None:
        try:
            self.app.destroy()
        except Exception:
            pass
        self._patch_load.stop()
        self._patch_save.stop()
        self._tmp.cleanup()

    def _assert_clean_layout(self, label: str) -> None:
        self.app.update_idletasks()
        self.app.update()
        errors: list[str] = []
        _check_no_overlap_or_clip(self.app.main, errors, "main")
        self.assertEqual(errors, [], f"Layout issues in '{label}':\n" + "\n".join(errors))

    def test_zero_overlap_across_sizes_and_modes(self) -> None:
        # 1. Default initial size
        self._assert_clean_layout("default")

        # 2. Switch across all 3 transports
        for tr_label in ("WebSocket GRBL", "xTool HTTP", "TCP / Telnet"):
            self.app.transport_var.set(tr_label)
            self.app._update_transport_controls()
            self._assert_clean_layout(f"transport={tr_label}")

        # 3. Toggle Console OPEN
        self.app._toggle_console_click()
        self._assert_clean_layout("console_open")

        # 4. Resize wider
        self.app.geometry("940x680")
        self._assert_clean_layout("resized_wide")

        # 5. Toggle Console CLOSED
        self.app._toggle_console_click()
        self._assert_clean_layout("console_closed_again")

        # 6. Check DriverSetupDialog has zero overlap
        dlg = gui_mod.DriverSetupDialog(self.app, None)
        dlg.update_idletasks()
        dlg.update()
        dlg_errors: list[str] = []
        _check_no_overlap_or_clip(dlg, dlg_errors, "driver_dialog")
        dlg.destroy()
        self.assertEqual(dlg_errors, [], "\n".join(dlg_errors))

        # 7. Check InfoDialog has zero overlap
        info_dlg = gui_mod.InfoDialog(self.app, None)
        info_dlg.update_idletasks()
        info_dlg.update()
        info_errors: list[str] = []
        _check_no_overlap_or_clip(info_dlg, info_errors, "info_dialog")
        info_dlg.destroy()
        self.assertEqual(info_errors, [], "\n".join(info_errors))

    def test_profile_new_select_and_remove(self) -> None:
        # Fresh launch: 0 saved lasers, no default brand, Remove disabled
        self.assertEqual(len(self.app.config_data.profiles), 0)
        self.assertEqual(self.app.profile_var.get(), gui_mod.NO_LASER_PLACEHOLDER)
        self.assertEqual(self.app.brand_var.get(), gui_mod.BRAND_PLACEHOLDER)
        self.assertEqual(self.app.host_var.get(), "")
        self.assertEqual(str(self.app.remove_profile_btn.cget("state")), "disabled")

        # Create first laser -> Remove enabled
        self.app._new_profile(name="My Workshop Laser")
        self.assertEqual(len(self.app.config_data.profiles), 1)
        self.assertEqual(self.app.profile_var.get(), "My Workshop Laser")
        self.assertEqual(str(self.app.remove_profile_btn.cget("state")), "normal")

        # Create second laser
        self.app._new_profile(name="Creality Falcon")
        self.assertEqual(len(self.app.config_data.profiles), 2)
        self.assertEqual(self.app.profile_var.get(), "Creality Falcon")

        # Remove second -> back to first
        self.app._remove_profile(confirm=False)
        self.assertEqual(len(self.app.config_data.profiles), 1)
        self.assertEqual(self.app.profile_var.get(), "My Workshop Laser")

        # Remove last laser -> cleanly returns to empty global slate
        self.app._remove_profile(confirm=False)
        self.assertEqual(len(self.app.config_data.profiles), 0)
        self.assertEqual(self.app.profile_var.get(), gui_mod.NO_LASER_PLACEHOLDER)
        self.assertEqual(self.app.brand_var.get(), gui_mod.BRAND_PLACEHOLDER)
        self.assertEqual(str(self.app.remove_profile_btn.cget("state")), "disabled")

        # Saving from blank slate prompts/creates a new profile with current form values
        self.app.host_var.set("192.168.1.99")
        self.app.port_var.set("81")
        self.app._save_current_profile(name_if_empty="Saved Directly")
        self.assertEqual(len(self.app.config_data.profiles), 1)
        self.assertEqual(self.app.config_data.active_profile().host, "192.168.1.99")
        self.assertEqual(self.app.config_data.active_profile().port, 81)

    def test_compact_brand_and_quick_port_dropdowns(self) -> None:
        # Brand labels should be concise (<= 30 chars)
        for p in BRAND_PRESETS:
            self.assertLessEqual(len(p.label), 30, f"Brand label too long: {p.label}")

        # Select Quick Port for FluidNC WS :81
        ws_item = next(q[0] for q in QUICK_PORTS if q[1] == 81)
        self.app.quick_port_var.set(ws_item)
        self.app._on_quick_port_selected()
        self.assertEqual(self.app.port_var.get(), "81")
        self.assertEqual(self.app.transport_var.get(), "WebSocket GRBL")


if __name__ == "__main__":
    unittest.main()
