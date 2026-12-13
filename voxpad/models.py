# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Dr. Parth Joshi (GitHub: blacxsnow)
"""whisper.cpp model discovery and download."""

from __future__ import annotations

import os
import re
import threading
import time
from pathlib import Path
from typing import Callable, Optional
from urllib.request import Request, urlopen

from . import paths

_DOWNLOAD_ROOT = "https://huggingface.co/ggerganov/whisper.cpp/resolve/main"
_NAME_RE = re.compile(r"^[A-Za-z0-9._-]+$")

# Rough download sizes, only used to make the prompt friendlier and to reject
# obviously truncated files.
KNOWN_SIZES_MB = {
    "tiny": 75,
    "tiny.en": 75,
    "base": 142,
    "base.en": 142,
    "small": 466,
    "small.en": 466,
    "medium": 1500,
    "medium.en": 1500,
    "large-v3": 3100,
    "large-v3-turbo": 1620,
}

ProgressCallback = Callable[[int, int], None]

# One lock per model in this process. A second caller waits instead of opening
# the same .part file with "wb" and interleaving two downloads.
_locks_guard = threading.Lock()
_model_locks: dict[str, threading.Lock] = {}


class ModelError(RuntimeError):
    pass


def model_filename(name: str) -> str:
    return f"ggml-{name}.bin"


def is_valid_name(name: str) -> bool:
    return bool(name) and bool(_NAME_RE.match(name))


def _model_lock(name: str) -> threading.Lock:
    with _locks_guard:
        lock = _model_locks.get(name)
        if lock is None:
            lock = threading.Lock()
            _model_locks[name] = lock
        return lock


def _min_expected_bytes(name: str) -> int:
    expected_mb = KNOWN_SIZES_MB.get(name)
    if expected_mb is None:
        return 1_000_000
    # Real files vary a little between conversions; 60% still catches a
    # truncated download that was incorrectly renamed to the final name.
    return int(expected_mb * 1024 * 1024 * 0.6)


def looks_complete(path: Path, name: str) -> bool:
    """Size sanity check that rejects truncated or still-growing files."""
    try:
        size = path.stat().st_size
    except OSError:
        return False
    return size >= _min_expected_bytes(name)


def candidate_paths(name: str) -> list[Path]:
    """Places a model may already live, most preferred first."""
    filename = model_filename(name)
    return [paths.models_dir() / filename]


def _resolve_configured_path(name: str) -> Optional[Path]:
    """Return a valid explicit path when the setting is one."""
    if not name:
        return None
    candidate = Path(name).expanduser()
    if candidate.is_file():
        return candidate
    return None


def find_model(name: str) -> Optional[Path]:
    explicit = _resolve_configured_path(name)
    if explicit is not None:
        return explicit
    if not is_valid_name(name):
        return None
    for candidate in candidate_paths(name):
        if looks_complete(candidate, name):
            return candidate
    return None


def _acquire_file_lock(name: str, cancel: Optional[threading.Event]):
    """Cross-process lock so two VoxPad instances cannot write the same model."""
    try:
        import fcntl
    except ImportError:  # pragma: no cover - Linux only in practice
        return None

    lock_path = paths.models_dir() / f".{model_filename(name)}.lock"
    handle = lock_path.open("w")
    try:
        while True:
            if cancel is not None and cancel.is_set():
                raise ModelError("Download cancelled")
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return handle
            except BlockingIOError:
                time.sleep(0.2)
    except BaseException:
        handle.close()
        raise


def _release_file_lock(handle) -> None:
    if handle is None:
        return
    try:
        import fcntl

        fcntl.flock(handle, fcntl.LOCK_UN)
    except Exception:
        pass
    finally:
        try:
            handle.close()
        except Exception:
            pass


def _discard_stale_partials(name: str) -> None:
    """Remove legacy .part files from before unique temp names were used."""
    directory = paths.models_dir()
    filename = model_filename(name)
    for pattern in (f"{filename}.part", f".{filename}.part.*"):
        for path in directory.glob(pattern):
            try:
                path.unlink()
            except OSError:
                pass


def download_model(
    name: str,
    progress: Optional[ProgressCallback] = None,
    cancel: Optional[threading.Event] = None,
) -> Path:
    """Download ``ggml-<name>.bin`` exactly once, even with concurrent callers."""
    if not is_valid_name(name):
        raise ModelError(f"Invalid model name: {name!r}")
    paths.models_dir().mkdir(parents=True, exist_ok=True)
    destination = paths.models_dir() / model_filename(name)
    if looks_complete(destination, name):
        return destination

    lock = _model_lock(name)
    with lock:
        # Another thread in this process may have finished while we waited.
        if looks_complete(destination, name):
            return destination

        file_lock = _acquire_file_lock(name, cancel)
        try:
            # Another process may have finished while we waited for the lock.
            if looks_complete(destination, name):
                return destination
            _discard_stale_partials(name)

            partial = destination.with_name(
                f".{model_filename(name)}.part.{os.getpid()}.{threading.get_ident()}"
            )
            url = f"{_DOWNLOAD_ROOT}/{model_filename(name)}"
            request = Request(url, headers={"User-Agent": "VoxPad/0.1"})
            try:
                with urlopen(request, timeout=60) as response, partial.open("xb") as handle:
                    total = int(response.headers.get("Content-Length") or 0)
                    done = 0
                    while True:
                        if cancel is not None and cancel.is_set():
                            raise ModelError("Download cancelled")
                        chunk = response.read(1024 * 256)
                        if not chunk:
                            break
                        handle.write(chunk)
                        done += len(chunk)
                        if progress is not None:
                            progress(done, total)
                if total and done != total:
                    raise ModelError(
                        f"Incomplete download: got {done} of {total} bytes"
                    )
                if not looks_complete(partial, name):
                    raise ModelError("Downloaded file is unexpectedly small")
                if cancel is not None and cancel.is_set():
                    raise ModelError("Download cancelled")
                os.replace(partial, destination)
            except Exception:
                try:
                    partial.unlink()
                except OSError:
                    pass
                raise
        finally:
            _release_file_lock(file_lock)
    return destination
