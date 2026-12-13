# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Dr. Parth Joshi (GitHub: blacxsnow)
"""Minimal webrtcvad binding.

The upstream ``webrtcvad.py`` imports ``pkg_resources`` only to read its own
version string. Recent setuptools releases removed that module, so importing
the package fails even though the compiled extension is fine. This wrapper
talks to the extension directly and keeps the app independent of setuptools.
"""

from __future__ import annotations

try:
    import _webrtcvad as _native
except ImportError:  # pragma: no cover - optional at runtime
    _native = None

AVAILABLE = _native is not None


class Vad:
    def __init__(self, mode: int = 2) -> None:
        if _native is None:
            raise RuntimeError("webrtcvad native extension is not installed")
        self._vad = _native.create()
        _native.init(self._vad)
        self.set_mode(mode)

    def set_mode(self, mode: int) -> None:
        _native.set_mode(self._vad, int(mode))

    def is_speech(self, frame: bytes, sample_rate: int = 16000, length: int = None) -> bool:  # type: ignore[assignment]
        length = length or int(len(frame) / 2)
        if length * 2 > len(frame):
            raise IndexError("frame is shorter than the declared length")
        return bool(_native.process(self._vad, int(sample_rate), frame, length))
