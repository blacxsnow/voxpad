# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Dr. Parth Joshi (GitHub: blacxsnow)
"""Asset tests for the custom tray icons."""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtGui import QIcon  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

_app = QApplication.instance() or QApplication([])


class TrayIconTests(unittest.TestCase):
    def test_tray_icons_render_at_common_sizes(self) -> None:
        for name in ("voxpad-tray.svg", "voxpad-tray-active.svg"):
            path = ROOT / "assets" / name
            self.assertTrue(path.is_file(), name)
            icon = QIcon(str(path))
            self.assertFalse(icon.isNull(), name)
            for size in (16, 22, 24, 32, 48, 64):
                pixmap = icon.pixmap(size, size)
                self.assertFalse(pixmap.isNull(), f"{name} at {size}px")
                self.assertEqual((pixmap.width(), pixmap.height()), (size, size))
            image = icon.pixmap(64, 64).toImage()
            self.assertEqual(image.pixelColor(0, 0).alpha(), 0, name)
            self.assertEqual(image.pixelColor(32, 30).alpha(), 255, name)

    def test_idle_and_active_icons_use_different_colours(self) -> None:
        idle = QIcon(str(ROOT / "assets/voxpad-tray.svg")).pixmap(64, 64).toImage()
        active = QIcon(str(ROOT / "assets/voxpad-tray-active.svg")).pixmap(64, 64).toImage()
        idle_fill = idle.pixelColor(10, 32)
        active_fill = active.pixelColor(10, 32)
        self.assertGreater(idle_fill.blue(), idle_fill.red())
        self.assertGreater(active_fill.red(), active_fill.blue())


if __name__ == "__main__":
    unittest.main()
