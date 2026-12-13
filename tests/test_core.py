# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Dr. Parth Joshi (GitHub: blacxsnow)
"""Headless unit tests: ``.venv/bin/python -m unittest discover -s tests``."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from voxpad.dictation import (  # noqa: E402
    _downmix,
    _resample_float,
    filter_non_speech,
    match_command,
    normalize_text,
)
from voxpad import models  # noqa: E402


class CommandTests(unittest.TestCase):
    def test_exact_phrases(self) -> None:
        self.assertEqual(match_command("New paragraph."), "new_paragraph")
        self.assertEqual(match_command(" new line "), "new_line")
        self.assertEqual(match_command("next line."), "new_line")
        self.assertEqual(match_command("line break"), "new_line")
        self.assertEqual(match_command("bullet point"), "new_bullet")
        self.assertEqual(match_command("stop listening"), "stop")

    def test_normal_speech_is_not_a_command(self) -> None:
        self.assertIsNone(match_command("I need a new line item in the report"))
        self.assertIsNone(match_command("delete that file later"))
        self.assertIsNone(match_command("scratch that"))
        self.assertIsNone(match_command("delete that"))


class TextTests(unittest.TestCase):
    def test_hallucinations_are_dropped(self) -> None:
        for text in ("", "   ", "[BLANK_AUDIO]", "[MUSIC]", "♪♪", "..."):
            self.assertEqual(filter_non_speech(text), "", text)

    def test_real_sentences_survive(self) -> None:
        self.assertEqual(
            filter_non_speech(" Hello, world. "), "Hello, world."
        )

    def test_whitespace_normalized(self) -> None:
        self.assertEqual(normalize_text("hello   world \n next"), "hello world\nnext")


class AudioTests(unittest.TestCase):
    def test_resample_length(self) -> None:
        samples = np.zeros(4800, dtype=np.float32)
        self.assertEqual(len(_resample_float(samples, 48000, 16000)), 1600)
        self.assertEqual(len(_resample_float(samples, 16000, 16000)), 4800)

    def test_downmix(self) -> None:
        stereo = np.array([[1000, 3000], [200, 400]], dtype=np.int16)
        mono = np.frombuffer(_downmix(stereo.tobytes(), 2), dtype=np.int16)
        self.assertEqual(mono.tolist(), [2000, 300])


class ModelTests(unittest.TestCase):
    def test_name_validation(self) -> None:
        self.assertTrue(models.is_valid_name("small.en"))
        self.assertFalse(models.is_valid_name("../../etc/passwd"))
        self.assertFalse(models.is_valid_name(""))

    def test_model_lookup_is_self_contained(self) -> None:
        # No external application's model directory is searched.
        self.assertIsNone(models.find_model("definitely-not-installed-model"))


if __name__ == "__main__":
    unittest.main()
