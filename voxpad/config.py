# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Dr. Parth Joshi (GitHub: blacxsnow)
"""Persistent configuration for VoxPad.

The app deliberately keeps a tiny JSON file instead of dconf/GSettings: it is
easy to inspect, survives reinstalls, and lets the launcher read it in shell if
needed.
"""

from __future__ import annotations

import copy
import json
import os
import tempfile
from pathlib import Path
from typing import Any

from . import paths

DEFAULT_CONFIG: dict[str, Any] = {
    # Speech recognition
    "model": "small.en",  # a name (ggml-<name>.bin) or an absolute path
    "language": "en",
    "n_threads": 0,  # 0 = auto (min(6, CPU count))
    "gpu_device": 0,  # whisper.cpp GPU index (0 = first GPU/Vulkan device)
    "model_idle_unload_s": 300,  # release model RAM/VRAM after idle; 0 = never
    "audio_device": None,  # PyAudio input device index, None = system default
    "vad_aggressiveness": 2,  # webrtcvad 0..3
    "silence_ms": 700,  # end an utterance after this much silence
    "min_speech_ms": 250,  # ignore shorter blips
    "max_utterance_s": 20,
    # Text handling
    "insert_mode": "end",  # "end" appends, "cursor" inserts at the caret
    "auto_capitalize": True,
    "trailing_space": True,
    "voice_commands": True,
    "smart_punctuation": True,
    "normalize_numbers": True,
    "languagetool_live": True,
    "deep_engine": "proofbird",  # proofbird | kotoshu | languagetool
    # Editor
    "last_file": "",  # empty = default notes file
    "autosave": True,
    "autosave_ms": 1200,
    "wrap": True,
    "line_numbers": False,
    "highlight_line": False,
    "font": "Monospace 11",
    "window_width": 900,
    "window_height": 640,
    "close_to_tray": True,
    "dictation_on_start": False,
}


def _merge(defaults: dict[str, Any], loaded: dict[str, Any]) -> dict[str, Any]:
    result = copy.deepcopy(defaults)
    for key, value in loaded.items():
        if key in result and isinstance(result[key], dict) and isinstance(value, dict):
            result[key] = _merge(result[key], value)
        else:
            result[key] = value
    return result


def load_config() -> dict[str, Any]:
    path = paths.config_file()
    try:
        with path.open("r", encoding="utf-8") as handle:
            raw = json.load(handle)
        if not isinstance(raw, dict):
            raise ValueError("configuration root is not an object")
    except FileNotFoundError:
        return copy.deepcopy(DEFAULT_CONFIG)
    except (OSError, ValueError):
        return copy.deepcopy(DEFAULT_CONFIG)
    return _merge(DEFAULT_CONFIG, raw)


def save_config(config: dict[str, Any]) -> None:
    path = paths.config_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(config, indent=4, sort_keys=True) + "\n"
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=".config-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def notes_file(config: dict[str, Any]) -> Path:
    configured = str(config.get("last_file") or "").strip()
    if configured:
        return Path(configured).expanduser()
    return paths.default_notes_file()
