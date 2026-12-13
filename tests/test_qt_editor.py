# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Dr. Parth Joshi (GitHub: blacxsnow)
"""Headless Qt editor tests (offscreen platform)."""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication  # noqa: E402

from voxpad.qt_checkers import Diagnostic  # noqa: E402
from voxpad.qt_editor import NotesEditor  # noqa: E402

_app = QApplication.instance() or QApplication([])


class EditorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.editor = NotesEditor(
            {
                "font": "Monospace 11",
                "wrap": True,
                "line_numbers": False,
                "autosave": False,
                "insert_mode": "end",
                "auto_capitalize": True,
                "trailing_space": True,
            }
        )

    def tearDown(self) -> None:
        self.editor.close()

    def test_dictation_and_bullets(self) -> None:
        self.editor.insert_dictated("hello world.")
        self.editor.insert_bullet()
        self.editor.insert_dictated("first item")
        self.assertEqual(self.editor.toPlainText(), "Hello world.\n• First item ")

    def test_line_break(self) -> None:
        self.editor.insert_dictated("one")
        self.editor.insert_break("new_paragraph")
        self.editor.insert_dictated("two")
        self.assertEqual(self.editor.toPlainText(), "One\n\nTwo ")

    def test_find_and_replace(self) -> None:
        self.editor.setPlainText("one two one")
        self.assertTrue(self.editor.find_next("one", False))
        self.assertEqual(self.editor.replace_all("one", "three", False), 2)
        self.assertEqual(self.editor.toPlainText(), "three two three")

    def test_diagnostics_are_stored(self) -> None:
        self.editor.setPlainText("recieve")
        diag = Diagnostic(line=0, start=0, end=7, message="spelling", rule="SpellCheck", kind="spelling")
        self.editor.set_diagnostics([diag])
        self.assertEqual(self.editor._highlighter.diagnostics_for_line(0)[0].rule, "SpellCheck")
        self.editor.clear_diagnostics()
        self.assertEqual(self.editor._highlighter.diagnostics_for_line(0), [])


if __name__ == "__main__":
    unittest.main()
