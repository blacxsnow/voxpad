# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Dr. Parth Joshi (GitHub: blacxsnow)
"""LanguageTool integration for the Qt UI.

LanguageTool runs as a local Java server. It supplies spelling, grammar and
style matches for live paragraph checks and deep checks.
"""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import threading
import time
import urllib.request
import zipfile
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QObject, QThreadPool, QRunnable, QTimer, Signal, Slot

from . import paths

LANGUAGETOOL_VERSION = "6.6"
LANGUAGETOOL_URL = f"https://languagetool.org/download/LanguageTool-{LANGUAGETOOL_VERSION}.zip"


@dataclass
class Diagnostic:
    """A single underlineable issue, in LSP line/character coordinates."""

    line: int
    start: int
    end: int
    message: str
    rule: str
    kind: str = "grammar"  # "spelling" | "grammar"
    suggestions: list[str] = field(default_factory=list)
    source: str = ""
    raw: dict = field(default_factory=dict)


class _CheckSignals(QObject):
    result = Signal(int, list, str)  # generation, diagnostics, error
    status = Signal(str)


class LanguageToolChecker(QObject):
    """Lazy local LanguageTool server with live and deep checks."""

    result = Signal(int, list)  # generation, list[Diagnostic]
    error = Signal(int, str)
    status = Signal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(1)
        self._lock = threading.Lock()
        self._process: Optional[subprocess.Popen] = None
        self._port = 0
        self._generation = 0
        self._active_job = None
        self._idle = QTimer(self)
        self._idle.setSingleShot(True)
        self._idle.timeout.connect(self.stop_server)
        self._started = False

    # -- tools --------------------------------------------------------------

    def tool_root(self) -> Path:
        return paths.data_dir() / "tools/languagetool"

    def jar(self) -> Optional[Path]:
        root = self.tool_root() / f"LanguageTool-{LANGUAGETOOL_VERSION}"
        candidate = root / "languagetool-server.jar"
        return candidate if candidate.is_file() else None

    def available(self) -> bool:
        return self._java() is not None

    # -- public -------------------------------------------------------------

    def warmup(self) -> None:
        """Start the Java server without checking text."""
        self._idle.stop()

        class Warm(QRunnable):
            def __init__(inner_self) -> None:
                super().__init__()
                inner_self.signals = _CheckSignals()
                inner_self.signals.status.connect(self.status.emit)

            def run(inner_self) -> None:
                try:
                    self._ensure_server(inner_self.signals)
                    self._started = True
                    inner_self.signals.status.emit("Grammar server ready")
                except Exception as exc:
                    inner_self.signals.status.emit(f"Grammar unavailable: {exc}")

        self._pool.start(Warm())

    def check(self, text: str, language: str = "en-US") -> int:
        self._generation += 1
        generation = self._generation
        self._idle.stop()

        class Job(QRunnable):
            def __init__(inner_self) -> None:
                super().__init__()
                inner_self.signals = _CheckSignals()
                inner_self.signals.result.connect(self._on_job_result)
                inner_self.signals.status.connect(self.status.emit)

            def run(inner_self) -> None:
                try:
                    inner_self.signals.status.emit("Preparing LanguageTool…")
                    self._ensure_server(inner_self.signals)
                    inner_self.signals.status.emit("Checking grammar…")
                    diags = self._request(text, language)
                    inner_self.signals.result.emit(generation, diags, "")
                except Exception as exc:
                    try:
                        inner_self.signals.result.emit(generation, [], str(exc))
                    except RuntimeError:
                        pass

        self._active_job = Job()
        self._pool.start(self._active_job)
        return generation

    @Slot(int, list, str)
    def _on_job_result(self, generation: int, diagnostics: list, error: str) -> None:
        self._active_job = None
        if generation != self._generation:
            return
        self._started = True
        self._idle.start(600_000)
        if error:
            self.error.emit(generation, error)
        else:
            self.result.emit(generation, diagnostics)

    # -- server -------------------------------------------------------------

    def _ensure_server(self, signals: _CheckSignals) -> None:
        with self._lock:
            if self._process is not None and self._process.poll() is None:
                self._started = True
                return
            jar = self.jar()
            if jar is None:
                jar = self._download(signals)
            java = self._java()
            if not java:
                raise RuntimeError("Java 17+ is required for LanguageTool")
            self._port = self._free_port()
            root = jar.parent
            self._process = subprocess.Popen(
                [
                    java,
                    "-cp",
                    str(jar),
                    "org.languagetool.server.HTTPServer",
                    "--port",
                    str(self._port),
                    "--allow-origin",
                    "*",
                ],
                cwd=str(root),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            deadline = time.time() + 40
            while time.time() < deadline:
                if self._process.poll() is not None:
                    raise RuntimeError("LanguageTool server exited while starting")
                try:
                    with socket.create_connection(("127.0.0.1", self._port), timeout=0.5):
                        self._started = True
                        return
                except OSError:
                    time.sleep(0.25)
            raise RuntimeError("LanguageTool server did not start in time")

    def _download(self, signals: _CheckSignals) -> Path:
        root = self.tool_root()
        root.mkdir(parents=True, exist_ok=True)
        archive = root / f"LanguageTool-{LANGUAGETOOL_VERSION}.zip"
        target = root / f"LanguageTool-{LANGUAGETOOL_VERSION}"
        if not archive.is_file() or archive.stat().st_size < 10_000_000:
            signals.status.emit("Downloading LanguageTool (~250 MB)…")
            tmp = archive.with_suffix(".part")
            with urllib.request.urlopen(LANGUAGETOOL_URL, timeout=60) as response, tmp.open("wb") as handle:
                total = int(response.headers.get("Content-Length") or 0)
                done = 0
                while True:
                    chunk = response.read(1024 * 256)
                    if not chunk:
                        break
                    handle.write(chunk)
                    done += len(chunk)
                    if total and done % (10 * 1024 * 1024) < 256 * 1024:
                        signals.status.emit(f"Downloading LanguageTool… {done * 100 // total}%")
            tmp.replace(archive)
        if not target.is_dir():
            signals.status.emit("Extracting LanguageTool…")
            with zipfile.ZipFile(archive) as zf:
                zf.extractall(root)
        jar = target / "languagetool-server.jar"
        if not jar.is_file():
            raise RuntimeError("LanguageTool archive is missing languagetool-server.jar")
        return jar

    @staticmethod
    def _java() -> Optional[str]:
        java_home = os.environ.get("JAVA_HOME")
        if java_home:
            candidate = Path(java_home) / "bin/java"
            if candidate.is_file():
                return str(candidate)
        return shutil.which("java")

    @staticmethod
    def _free_port() -> int:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(("127.0.0.1", 0))
            return int(sock.getsockname()[1])

    def _request(self, text: str, language: str) -> list[Diagnostic]:
        if len(text) <= 12000:
            return self._request_chunk(text, language, text, 0)
        diagnostics: list[Diagnostic] = []
        for chunk, offset in _chunk_text(text):
            diagnostics.extend(self._request_chunk(chunk, language, text, offset))
        return diagnostics

    def _request_chunk(
        self, text: str, language: str, origin: str, origin_offset: int
    ) -> list[Diagnostic]:
        import requests

        response = requests.post(
            f"http://127.0.0.1:{self._port}/v2/check",
            data={"text": text, "language": language, "enabledOnly": "false"},
            timeout=30,
        )
        response.raise_for_status()
        payload = response.json()
        diagnostics: list[Diagnostic] = []
        for match in payload.get("matches") or []:
            local_offset = int(match.get("offset", 0))
            length = int(match.get("length", 0))
            offset = local_offset + origin_offset
            line, column = _offset_to_line_col(origin, offset)
            end_line, end_column = _offset_to_line_col(origin, offset + length)
            rule = match.get("rule") or {}
            issue_type = str(rule.get("issueType") or "")
            kind = "spelling" if issue_type == "misspelling" else "grammar"
            replacements = [
                str(rep.get("value", ""))
                for rep in match.get("replacements") or []
                if rep.get("value")
            ]
            diagnostics.append(
                Diagnostic(
                    line=line,
                    start=column,
                    end=end_column if end_line == line else 1_000_000,
                    message=str(match.get("message") or rule.get("description") or ""),
                    rule=str(rule.get("id") or ""),
                    kind=kind,
                    suggestions=replacements[:10],
                    source="LanguageTool",
                    raw={"offset": offset, "length": length},
                )
            )
        return diagnostics

    def stop_server(self) -> None:
        with self._lock:
            process = self._process
            self._process = None
            self._started = False
        if process is None:
            return
        try:
            process.terminate()
            process.wait(timeout=4)
        except Exception:
            try:
                process.kill()
            except Exception:
                pass

    def shutdown(self) -> None:
        self._generation += 1
        self._pool.waitForDone(1000)
        self._active_job = None
        self.stop_server()


def _chunk_text(text: str, limit: int = 12000) -> list[tuple[str, int]]:
    """Split text on line boundaries so LanguageTool stays under its size cap."""
    if len(text) <= limit:
        return [(text, 0)]
    chunks: list[tuple[str, int]] = []
    start = 0
    while start < len(text):
        end = min(start + limit, len(text))
        if end < len(text):
            newline = text.rfind("\n", start, end)
            if newline > start + limit // 2:
                end = newline + 1
        chunks.append((text[start:end], start))
        start = end
    return chunks


def _line_offsets(text: str) -> list[int]:
    """Absolute offset of the start of every line."""
    offsets = [0]
    offsets.extend(index + 1 for index, char in enumerate(text) if char == "\n")
    return offsets


def remap_diagnostics(
    diagnostics: list[Diagnostic],
    old_text: str,
    new_text: str,
    edit_start: int,
    removed: int,
    added: int,
) -> list[Diagnostic]:
    """Shift diagnostics after an edit and drop the ones it invalidated.

    Offsets are converted to absolute document positions first, so replacements
    that change length or insert newlines keep the untouched underlines in the
    right place.
    """
    if not diagnostics:
        return []
    edit_start = max(0, min(edit_start, len(old_text)))
    removed = max(0, min(removed, len(old_text) - edit_start))
    added = max(0, added)
    edit_end = edit_start + removed
    delta = added - removed
    old_lines = _line_offsets(old_text)
    remapped: list[Diagnostic] = []

    for diag in diagnostics:
        if diag.line < 0 or diag.line >= len(old_lines):
            continue
        base = old_lines[diag.line]
        line_end = (
            old_lines[diag.line + 1] - 1
            if diag.line + 1 < len(old_lines)
            else len(old_text)
        )
        start = min(max(base + diag.start, base), line_end)
        sentinel = diag.end >= 1_000_000
        end = line_end if sentinel else min(max(base + diag.end, start), line_end)

        if removed:
            if start < edit_end and end > edit_start:
                continue
            if start >= edit_end:
                start += delta
                end += delta
        else:
            # The suggestion being applied is a zero-length diagnostic exactly
            # at the insertion point; drop it along with spans it splits.
            if start == end == edit_start:
                continue
            if start < edit_start < end:
                continue
            if start >= edit_start:
                start += delta
                end += delta

        start = max(0, min(start, len(new_text)))
        end = max(start, min(end, len(new_text)))
        line, column = _offset_to_line_col(new_text, start)
        if sentinel:
            normalized_end = 1_000_000
        else:
            end_line, end_column = _offset_to_line_col(new_text, end)
            normalized_end = end_column if end_line == line else 1_000_000
        remapped.append(
            replace(diag, line=line, start=column, end=normalized_end)
        )
    return remapped


def _offset_to_line_col(text: str, offset: int) -> tuple[int, int]:
    offset = max(0, min(offset, len(text)))
    line = text.count("\n", 0, offset)
    last_newline = text.rfind("\n", 0, offset)
    column = offset if last_newline < 0 else offset - last_newline - 1
    return line, column
