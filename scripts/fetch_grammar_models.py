# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Dr. Parth Joshi (GitHub: blacxsnow)
"""Download the pinned static grammar models for the helper environment."""

from __future__ import annotations

import os
from pathlib import Path

from huggingface_hub import snapshot_download


def data_root() -> Path:
    base = os.environ.get("XDG_DATA_HOME")
    return (Path(base) if base else Path.home() / ".local/share") / "voxpad/tools/grammar"


def main() -> None:
    root = data_root()
    root.mkdir(parents=True, exist_ok=True)
    print("Fetching Proofbird GECToR model…")
    snapshot_download(
        "proofbird/gector-bert-en",
        revision="v2.4.0",
        local_dir=root / "proofbird",
    )
    print("Fetching Kotoshu grammar model…")
    snapshot_download(
        "kotoshu/grammar-en-cc",
        local_dir=root / "kotoshu",
    )
    print(f"Grammar models ready in {root}")


if __name__ == "__main__":
    main()
