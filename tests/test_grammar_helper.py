# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Dr. Parth Joshi (GitHub: blacxsnow)
"""Pure word-edit mapping tests for the static grammar helper."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from voxpad.grammar_helper import join_words, suggestions_from_words  # noqa: E402


def apply(text: str, edits: list[dict]) -> str:
    for edit in sorted(edits, key=lambda item: item["start"], reverse=True):
        start = edit["start"]
        end = start + edit["length"]
        text = text[:start] + edit["replacement"] + text[end:]
    return text


class GrammarHelperTests(unittest.TestCase):
    def test_replace_and_delete(self) -> None:
        text = "This are a test."
        edits = suggestions_from_words(text, ["This", "is", "a", "test", "."])
        self.assertEqual(apply(text, edits), "This is a test.")

    def test_insert_between_words_keeps_spacing(self) -> None:
        text = "I going home."
        edits = suggestions_from_words(text, ["I", "am", "going", "home", "."])
        self.assertEqual(apply(text, edits), "I am going home.")

    def test_append_at_end_keeps_spacing(self) -> None:
        text = "hello"
        edits = suggestions_from_words(text, ["hello", "world"])
        self.assertEqual(apply(text, edits), "hello world")

    def test_join_words_tightens_punctuation(self) -> None:
        self.assertEqual(join_words(["Hello", ",", "world", "!"]), "Hello, world!")


if __name__ == "__main__":
    unittest.main()
