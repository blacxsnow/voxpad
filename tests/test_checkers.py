# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Dr. Parth Joshi (GitHub: blacxsnow)
"""Pure helper tests for checker parsing."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from voxpad.qt_checkers import (  # noqa: E402
    Diagnostic,
    _chunk_text,
    _offset_to_line_col,
    remap_diagnostics,
)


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

    def test_remap_shifts_remaining_underlines(self) -> None:
        old = "This are a test. My brother have two cat."
        diags = [
            Diagnostic(0, old.index("are"), old.index("are") + 3, "agreement", "GEC"),
            Diagnostic(0, old.index("have"), old.index("have") + 4, "agreement", "GEC"),
            Diagnostic(0, old.index("cat"), old.index("cat") + 3, "plural", "GEC"),
        ]
        start = old.index("are")
        new = old[:start] + "is" + old[start + 3 :]
        out = remap_diagnostics(diags, old, new, start, 3, 2)
        self.assertEqual(
            [(d.start, d.end) for d in out],
            [
                (old.index("have") - 1, old.index("have") + 3),
                (old.index("cat") - 1, old.index("cat") + 2),
            ],
        )

    def test_remap_removes_spans_touched_by_the_edit(self) -> None:
        old = "This are a test."
        diags = [
            Diagnostic(0, 5, 8, "agreement", "GEC"),
            Diagnostic(0, 4, 10, "phrase", "LanguageTool"),
        ]
        new = old[:5] + "is" + old[8:]
        out = remap_diagnostics(diags, old, new, 5, 3, 2)
        self.assertEqual(out, [])

    def test_remap_keeps_sentinel_end(self) -> None:
        old = "This are a test. My brother have two cat."
        start = old.index("are")
        diag = Diagnostic(0, old.index("have"), 1_000_000, "agreement", "LanguageTool")
        new = old[:start] + "is" + old[start + 3 :]
        out = remap_diagnostics([diag], old, new, start, 3, 2)
        self.assertEqual(out[0].start, old.index("have") - 1)
        self.assertGreaterEqual(out[0].end, 1_000_000)

    def test_sentinel_diag_survives_edit_on_a_later_line(self) -> None:
        old = "First line.\nSecond line here."
        diag = Diagnostic(0, 6, 1_000_000, "style", "LanguageTool")
        new = "First line.\nA second line here."
        out = remap_diagnostics([diag], old, new, 12, 0, 2)
        self.assertEqual((out[0].line, out[0].start), (0, 6))
        self.assertGreaterEqual(out[0].end, 1_000_000)

    def test_remap_handles_inserted_newline(self) -> None:
        old = "one two"
        diag = Diagnostic(0, 4, 7, "word", "LanguageTool")
        new = "one \ntwo"
        out = remap_diagnostics([diag], old, new, 3, 0, 1)
        self.assertEqual((out[0].line, out[0].start, out[0].end), (1, 0, 3))

    def test_remap_drops_applied_insertion(self) -> None:
        old = "I going"
        diag = Diagnostic(0, 2, 2, "insert", "GEC:proofbird")
        new = "I am going"
        out = remap_diagnostics([diag], old, new, 2, 0, 3)
        self.assertEqual(out, [])

    def test_remap_grows_span_after_longer_replacement(self) -> None:
        old = "My brother have two cat."
        start = old.index("cat")
        diags = [
            Diagnostic(0, start, start + 3, "plural", "GEC"),
            Diagnostic(0, start + 3, start + 4, "punctuation", "LanguageTool"),
        ]
        new = old[:start] + "cats" + old[start + 3 :]
        out = remap_diagnostics(diags, old, new, start, 3, 4)
        self.assertEqual(len(out), 1)
        self.assertEqual((out[0].start, out[0].end), (start + 4, start + 5))


if __name__ == "__main__":
    unittest.main()
