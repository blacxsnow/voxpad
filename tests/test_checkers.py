# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Dr. Parth Joshi (GitHub: blacxsnow)
"""Pure helper tests for checker parsing."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from voxpad.qt_checkers import _chunk_text, _offset_to_line_col  # noqa: E402


class CheckerTests(unittest.TestCase):
    def test_chunking_respects_newlines(self) -> None:
        text = ("para one.\n" * 2000) + "tail"
        chunks = _chunk_text(text, 500)
        self.assertGreater(len(chunks), 1)
        self.assertEqual("".join(chunk for chunk, _ in chunks), text)
        offsets = [offset for _, offset in chunks]
        self.assertEqual(offsets, sorted(offsets))
        for chunk, offset in chunks:
            self.assertEqual(text[offset : offset + len(chunk)], chunk)
            self.assertLessEqual(len(chunk), 500)

    def test_offset_mapping(self) -> None:
        text = "one\ntwo three"
        self.assertEqual(_offset_to_line_col(text, 0), (0, 0))
        self.assertEqual(_offset_to_line_col(text, 4), (1, 0))
        self.assertEqual(_offset_to_line_col(text, 8), (1, 4))


if __name__ == "__main__":
    unittest.main()
