# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Dr. Parth Joshi (GitHub: blacxsnow)
"""Unit tests for deterministic dictation post-processing."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from voxpad.textproc import finalize_text  # noqa: E402


class PunctuationTests(unittest.TestCase):
    def test_spacing(self) -> None:
        self.assertEqual(finalize_text("hello , world ."), "Hello, world.")
        self.assertEqual(finalize_text("a ( b ) c"), "A (b) c")

    def test_capitalization(self) -> None:
        self.assertEqual(finalize_text("i am here and i'm fine"), "I am here and I'm fine")
        self.assertEqual(finalize_text("hello. next sentence"), "Hello. Next sentence")
        self.assertEqual(finalize_text("• hello there"), "• Hello there")

    def test_abbreviations_not_sentence_boundaries(self) -> None:
        self.assertEqual(
            finalize_text("this is e.g. an example. next sentence"),
            "This is e.g. an example. Next sentence",
        )

    def test_no_terminal_period_is_added(self) -> None:
        self.assertEqual(finalize_text("hello world"), "Hello world")
        self.assertEqual(finalize_text("was that okay"), "Was that okay")

    def test_decimals_are_untouched(self) -> None:
        self.assertEqual(finalize_text("3.14 is pi"), "3.14 is pi")


class NumberTests(unittest.TestCase):
    def test_times(self) -> None:
        self.assertEqual(finalize_text("five pm"), "5 PM")
        self.assertEqual(finalize_text("five thirty pm"), "5:30 PM")
        self.assertEqual(finalize_text("five oh five pm"), "5:05 PM")
        self.assertEqual(finalize_text("5pm"), "5 PM")

    def test_dates_and_years(self) -> None:
        self.assertEqual(
            finalize_text("December thirteenth twenty twenty-six"),
            "December 13, 2026",
        )
        self.assertEqual(finalize_text("the thirteenth of December"), "December 13")
        self.assertEqual(finalize_text("December twenty first twenty twenty-six"), "December 21, 2026")
        self.assertEqual(finalize_text("twenty twenty-six"), "2026")
        self.assertEqual(finalize_text("nineteen ninety-nine"), "1999")

    def test_money_and_percent(self) -> None:
        self.assertEqual(finalize_text("five hundred rupees"), "₹500")
        self.assertEqual(finalize_text("twenty dollars"), "$20")
        self.assertEqual(finalize_text("five pounds"), "£5")
        self.assertEqual(finalize_text("twenty percent"), "20%")
        self.assertEqual(finalize_text("point five percent"), "0.5%")
        self.assertEqual(finalize_text("500 rupees"), "₹500")
        self.assertEqual(finalize_text("1,200 dollars"), "$1,200")
        self.assertEqual(finalize_text("20 percent"), "20%")

    def test_multi_word_numbers_only(self) -> None:
        self.assertEqual(finalize_text("twenty five people"), "25 people")
        self.assertEqual(finalize_text("one hundred twenty"), "120")
        self.assertEqual(finalize_text("five point two"), "5.2")
        self.assertEqual(finalize_text("one idea"), "One idea")
        self.assertEqual(finalize_text("two options"), "Two options")

    def test_conjunction_is_preserved_between_amounts(self) -> None:
        self.assertEqual(
            finalize_text("it costs five hundred rupees and twenty percent tax."),
            "It costs ₹500 and 20% tax.",
        )

    def test_numbers_can_be_disabled(self) -> None:
        self.assertEqual(
            finalize_text("five pm", normalize_numbers=False),
            "Five pm",
        )


class ToggleTests(unittest.TestCase):
    def test_smart_punctuation_can_be_disabled(self) -> None:
        self.assertEqual(
            finalize_text("hello , world", smart_punctuation=False),
            "hello , world",
        )

    def test_capitalize_start_can_be_deferred(self) -> None:
        self.assertEqual(
            finalize_text("and then. next sentence", capitalize_start=False),
            "and then. Next sentence",
        )


if __name__ == "__main__":
    unittest.main()
