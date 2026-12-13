# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Dr. Parth Joshi (GitHub: blacxsnow)
"""Model lifecycle bookkeeping without loading a native model."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from voxpad.dictation import DictationService  # noqa: E402


class ModelLifecycleTests(unittest.TestCase):
    def test_unload_releases_reference_and_backend(self) -> None:
        service = DictationService()
        service._model = object()  # stand-in for a native Model
        service._backend = "Vulkan"
        self.assertTrue(service.model_loaded)
        self.assertTrue(service.unload_model("test"))
        self.assertFalse(service.model_loaded)
        self.assertEqual(service.backend, "unknown")

    def test_unload_without_model_is_a_noop(self) -> None:
        service = DictationService()
        self.assertFalse(service.unload_model("test"))

    def test_switching_model_unloads_the_old_one(self) -> None:
        service = DictationService()
        service._model = object()
        service._model_path = "old.bin"
        service._backend = "Vulkan"
        service.set_model_path("new.bin")
        self.assertFalse(service.model_loaded)


if __name__ == "__main__":
    unittest.main()
