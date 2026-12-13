# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Dr. Parth Joshi (GitHub: blacxsnow)
"""Pure helper tests for checker parsing."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from voxpad.qt_checkers import _extract_suggestions, _offset_to_line_col  # noqa: E402


class CheckerTests(unittest.TestCase):
    def test_offset_mapping(self) -> None:
        text = "one\ntwo three"
        self.assertEqual(_offset_to_line_col(text, 0), (0, 0))
        self.assertEqual(_offset_to_line_col(text, 4), (1, 0))
        self.assertEqual(_offset_to_line_col(text, 8), (1, 4))

    def test_suggestion_cleanup(self) -> None:
        raw = {"suggestions": ["Replace with: “receive”", "Replace with: \"the\"", "keep"]}
        self.assertEqual(_extract_suggestions(raw), ["receive", "the", "keep"])


if __name__ == "__main__":
    unittest.main()
