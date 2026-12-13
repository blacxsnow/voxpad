# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Dr. Parth Joshi (GitHub: blacxsnow)
"""XDG paths used by VoxPad."""

from __future__ import annotations

import os
from pathlib import Path

APP_SLUG = "voxpad"


def _xdg(env: str, fallback: str) -> Path:
    value = os.environ.get(env)
    return Path(value) if value else Path.home() / fallback


def config_dir() -> Path:
    return _xdg("XDG_CONFIG_HOME", ".config") / APP_SLUG


def data_dir() -> Path:
    return _xdg("XDG_DATA_HOME", ".local/share") / APP_SLUG


def state_dir() -> Path:
    return _xdg("XDG_STATE_HOME", ".local/state") / APP_SLUG


def models_dir() -> Path:
    return data_dir() / "models"


def config_file() -> Path:
    return config_dir() / "config.json"


def log_file() -> Path:
    return state_dir() / "voxpad.log"


def _documents_dir() -> Path:
    """Resolve the user's Documents directory from the XDG user dirs file."""
    user_dirs = config_dir_from_home() / "user-dirs.dirs"
    try:
        for line in user_dirs.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line.startswith("XDG_DOCUMENTS_DIR="):
                raw = line.split("=", 1)[1].strip().strip('"')
                raw = raw.replace("$HOME", str(Path.home()))
                return Path(raw)
    except OSError:
        pass
    return Path.home() / "Documents"


def config_dir_from_home() -> Path:
    return _xdg("XDG_CONFIG_HOME", ".config")


def default_notes_file() -> Path:
    return _documents_dir() / "VoxPad" / "notes.txt"


def ensure_dirs() -> None:
    for path in (config_dir(), data_dir(), models_dir(), state_dir(), default_notes_file().parent):
        path.mkdir(parents=True, exist_ok=True)
