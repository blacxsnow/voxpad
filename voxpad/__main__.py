# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Dr. Parth Joshi (GitHub: blacxsnow)
"""Module entry point: ``python -m voxpad``."""

from __future__ import annotations

import logging
import sys

from . import paths


def _configure_logging() -> None:
    paths.ensure_dirs()
    handlers: list[logging.Handler] = [logging.StreamHandler(sys.stderr)]
    try:
        handlers.append(logging.FileHandler(paths.log_file(), encoding="utf-8"))
    except OSError:
        pass
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=handlers,
    )


def main() -> int:
    _configure_logging()
    from .qt_app import main as app_main

    return app_main()


if __name__ == "__main__":
    raise SystemExit(main())
