# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Dr. Parth Joshi (GitHub: blacxsnow)
"""Spelling/grammar integration for the Qt UI.

Harper runs as a persistent LSP server (millisecond lints); LanguageTool runs
as an optional local Java server for on-demand deep checks.
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import threading
import time
import urllib.request
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import QObject, QProcess, QThreadPool, QRunnable, QTimer, Signal, Slot

from . import paths

HARPER_VERSION = "3.4.0"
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


def _extract_suggestions(raw: dict) -> list[str]:
    suggestions: list[str] = []
    for item in raw.get("suggestions", []) or []:
        text = str(item)
        if text.startswith("Replace with:"):
            text = text.split(":", 1)[1].strip().strip("“”\"'")
        if text:
            suggestions.append(text)
    return suggestions


class HarperClient(QObject):
    """Minimal LSP client for harper-ls."""

    diagnostics_ready = Signal(str, list)  # uri, list[Diagnostic]
    started = Signal(bool)  # available
    log = Signal(str)

    def __init__(self, user_dict: Path, dialect: str = "American", parent=None) -> None:
        super().__init__(parent)
        self._user_dict = user_dict
        self._dialect = dialect
        self._proc: Optional[QProcess] = None
        self._buffer = bytearray()
        self._next_id = 100
        self._action_callbacks: dict[int, Callable[[list], None]] = {}
        self._uri = ""
        self._version = 0
        self._started = False

    # -- process ------------------------------------------------------------

    def binary(self) -> Optional[str]:
        env = os.environ.get("VOXPAD_HARPER")
        if env and Path(env).is_file():
            return env
        candidates = [
            paths.data_dir() / "tools/harper/harper-ls",
            Path.home() / ".local/share/voxpad/tools/harper/harper-ls",
        ]
        for candidate in candidates:
            if candidate.is_file() and os.access(candidate, os.X_OK):
                return str(candidate)
        return shutil.which("harper-ls")

    def start(self) -> bool:
        if self._proc is not None and self._proc.state() != QProcess.ProcessState.NotRunning:
            return True
        binary = self.binary()
        if not binary:
            self.log.emit("Harper is not installed; spelling/grammar disabled")
            self.started.emit(False)
            return False
        self._user_dict.parent.mkdir(parents=True, exist_ok=True)
        try:
            self._user_dict.touch(exist_ok=True)
        except OSError:
            pass
        self._proc = QProcess(self)
        self._proc.setProgram(binary)
        self._proc.setArguments(["--stdio"])
        self._proc.readyReadStandardOutput.connect(self._read_stdout)
        self._proc.finished.connect(self._on_finished)
        self._proc.start()
        if not self._proc.waitForStarted(4000):
            self.log.emit("Harper failed to start")
            self.started.emit(False)
            return False
        self._request(
            "initialize",
            {
                "processId": None,
                "rootUri": None,
                "capabilities": {},
                "workspaceFolders": None,
            },
        )
        return True

    def _on_finished(self, *_args) -> None:
        self._started = False
        self.started.emit(False)

    def shutdown(self) -> None:
        if self._proc is None:
            return
        try:
            self._notify("exit", {})
            self._proc.terminate()
            if not self._proc.waitForFinished(800):
                self._proc.kill()
                self._proc.waitForFinished(400)
        except Exception:
            pass
        self._proc = None

    # -- LSP plumbing -------------------------------------------------------

    def _send(self, payload: dict) -> None:
        if self._proc is None:
            return
        data = json.dumps(payload).encode("utf-8")
        self._proc.write(f"Content-Length: {len(data)}\r\n\r\n".encode("ascii") + data)

    def _notify(self, method: str, params: dict) -> None:
        self._send({"jsonrpc": "2.0", "method": method, "params": params})

    def _request(self, method: str, params: dict, callback=None) -> int:
        self._next_id += 1
        request_id = self._next_id
        if callback is not None:
            self._action_callbacks[request_id] = callback
        self._send({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})
        return request_id

    def _read_stdout(self) -> None:
        if self._proc is None:
            return
        self._buffer.extend(self._proc.readAllStandardOutput().data())
        while True:
            header_end = self._buffer.find(b"\r\n\r\n")
            if header_end < 0:
                return
            header = bytes(self._buffer[:header_end]).decode("ascii", "replace")
            length = 0
            for line in header.split("\r\n"):
                if line.lower().startswith("content-length:"):
                    length = int(line.split(":", 1)[1].strip())
                    break
            body_start = header_end + 4
            if len(self._buffer) < body_start + length:
                return
            body = bytes(self._buffer[body_start : body_start + length])
            del self._buffer[: body_start + length]
            try:
                self._handle(json.loads(body.decode("utf-8")))
            except Exception:
                continue

    def _handle(self, message: dict) -> None:
        method = message.get("method")
        if method is None:
            request_id = message.get("id")
            callback = self._action_callbacks.pop(request_id, None)
            if callback is not None:
                callback(message.get("result") or [])
            return

        if method == "textDocument/publishDiagnostics":
            params = message.get("params") or {}
            uri = str(params.get("uri") or "")
            if uri != self._uri:
                return
            diagnostics = []
            for raw in params.get("diagnostics") or []:
                rng = raw.get("range") or {}
                start = rng.get("start") or {}
                end = rng.get("end") or {}
                code = str(raw.get("code") or "")
                kind = "spelling" if code == "SpellCheck" or "spell" in str(raw.get("message", "")).lower() else "grammar"
                start_line = int(start.get("line", 0))
                end_line = int(end.get("line", start_line))
                diagnostics.append(
                    Diagnostic(
                        line=start_line,
                        start=int(start.get("character", 0)),
                        end=int(end.get("character", 0)) if end_line == start_line else 1_000_000,
                        message=str(raw.get("message") or code),
                        rule=code,
                        kind=kind,
                        suggestions=_extract_suggestions(raw),
                        source="Harper",
                        raw=raw,
                    )
                )
            self.diagnostics_ready.emit(uri, diagnostics)
            return

        if method == "workspace/configuration":
            items = (message.get("params") or {}).get("items") or []
            settings = {
                "harper-ls": {
                    "dialect": self._dialect,
                    "userDictPath": str(self._user_dict),
                }
            }
            self._send(
                {
                    "jsonrpc": "2.0",
                    "id": message.get("id"),
                    "result": [settings for _ in items],
                }
            )
            return

        if message.get("id") is not None and "method" in message:
            # client/registerCapability, workspace/workspaceFolders, ...
            self._send({"jsonrpc": "2.0", "id": message["id"], "result": None})
            return

        if method == "window/logMessage":
            text = str((message.get("params") or {}).get("message") or "")
            if text:
                self.log.emit(text)

        if method == "initialize-result":
            self._started = True

    # -- document -----------------------------------------------------------

    def open_document(self, uri: str, text: str) -> None:
        if not self._proc or not self._started:
            return
        if uri != self._uri:
            if self._uri:
                self._notify("textDocument/didClose", {"textDocument": {"uri": self._uri}})
            self._uri = uri
            self._version = 1
            self._notify(
                "textDocument/didOpen",
                {
                    "textDocument": {
                        "uri": uri,
                        "languageId": "plaintext",
                        "version": self._version,
                        "text": text,
                    }
                },
            )
        else:
            self._version += 1
            self._notify(
                "textDocument/didChange",
                {
                    "textDocument": {"uri": uri, "version": self._version},
                    "contentChanges": [{"text": text}],
                },
            )

    def request_actions(
        self, uri: str, diagnostic: Diagnostic, callback: Callable[[list], None]
    ) -> None:
        if not self._proc:
            callback([])
            return
        raw = diagnostic.raw or {
            "range": {
                "start": {"line": diagnostic.line, "character": diagnostic.start},
                "end": {"line": diagnostic.line, "character": diagnostic.end},
            },
            "message": diagnostic.message,
            "code": diagnostic.rule,
            "source": diagnostic.source,
        }
        self._request(
            "textDocument/codeAction",
            {
                "textDocument": {"uri": uri},
                "range": raw.get("range"),
                "context": {"diagnostics": [raw]},
            },
            callback,
        )

    def execute(self, command: str, arguments: list) -> None:
        if not self._proc:
            return
        self._request("workspace/executeCommand", {"command": command, "arguments": arguments})

    # -- initialize response ------------------------------------------------

    def _handle_init(self, result: dict) -> None:
        self._started = True
        self._notify("initialized", {})
        self.started.emit(True)


# The initialize response is an ordinary response; hook it specially.
_orig_handle = HarperClient._handle


def _handle_wrapper(self: HarperClient, message: dict) -> None:
    if message.get("id") and "result" in message and not message.get("method"):
        result = message.get("result")
        if isinstance(result, dict) and "capabilities" in result:
            self._handle_init(result)
            return
    _orig_handle(self, message)


HarperClient._handle = _handle_wrapper  # type: ignore[method-assign]


class _CheckSignals(QObject):
    result = Signal(int, list, str)  # generation, diagnostics, error
    status = Signal(str)


class LanguageToolChecker(QObject):
    """Lazy local LanguageTool server with on-demand checks."""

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

    def tool_root(self) -> Path:
        return paths.data_dir() / "tools/languagetool"

    def jar(self) -> Optional[Path]:
        root = self.tool_root() / f"LanguageTool-{LANGUAGETOOL_VERSION}"
        candidate = root / "languagetool-server.jar"
        return candidate if candidate.is_file() else None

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
                    inner_self.signals.status.emit("Deep checking…")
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
        self._finish(generation, diagnostics, error)

    def _finish(self, generation: int, diagnostics: list, error: str) -> None:
        self._active_job = None
        if generation != self._generation:
            return
        self._idle.start(600_000)
        if error:
            self.error.emit(generation, error)
        else:
            self.result.emit(generation, diagnostics)

    def _ensure_server(self, signals: _CheckSignals) -> None:
        with self._lock:
            if self._process is not None and self._process.poll() is None:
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
                    signals.progress.emit(done, total)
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
            offset = int(match.get("offset", 0))
            length = int(match.get("length", 0))
            line, column = _offset_to_line_col(text, offset)
            end_line, end_column = _offset_to_line_col(text, offset + length)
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


def _offset_to_line_col(text: str, offset: int) -> tuple[int, int]:
    offset = max(0, min(offset, len(text)))
    line = text.count("\n", 0, offset)
    last_newline = text.rfind("\n", 0, offset)
    column = offset if last_newline < 0 else offset - last_newline - 1
    return line, column
