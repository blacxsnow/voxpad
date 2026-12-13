# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Dr. Parth Joshi (GitHub: blacxsnow)
"""Qt client for the static grammar-correction helper."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QObject, QProcess, Signal


class GrammarHelperClient(QObject):
    ready = Signal(str)  # engine loaded
    failed = Signal(str)
    result = Signal(int, str, list)  # request id, engine, edits
    error = Signal(int, str)
    status = Signal(str)

    def __init__(self, project_root: Path, parent=None) -> None:
        super().__init__(parent)
        self._root = project_root
        self._process: Optional[QProcess] = None
        self._buffer = bytearray()
        self._next_id = 0
        self._loaded = ""
        self._pending_load = 0

    def _python(self) -> Path:
        return self._root / ".venv-grammar/bin/python"

    def available(self) -> bool:
        return self._python().is_file() and (
            self._root / "voxpad/grammar_helper.py"
        ).is_file()

    def _ensure_process(self) -> bool:
        if self._process is not None and self._process.state() != QProcess.ProcessState.NotRunning:
            return True
        if not self.available():
            self.failed.emit(
                "Static grammar helper is not installed. Run setup.sh to create .venv-grammar and fetch the models."
            )
            return False
        process = QProcess(self)
        process.setProgram(str(self._python()))
        process.setArguments([str(self._root / "voxpad/grammar_helper.py")])
        process.setProcessEnvironment(_make_env(dict(os.environ)))
        process.readyReadStandardOutput.connect(self._read_stdout)
        process.readyReadStandardError.connect(self._read_stderr)
        process.finished.connect(self._on_finished)
        process.start()
        if not process.waitForStarted(4000):
            self.failed.emit("Could not start the static grammar helper")
            return False
        self._process = process
        return True

    def _send(self, payload: dict) -> int:
        self._next_id += 1
        payload["id"] = self._next_id
        if self._process is None:
            return 0
        data = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
        self._process.write(data)
        return self._next_id

    def loaded_engine(self) -> str:
        return self._loaded

    def load(self, engine: str) -> bool:
        if self._loaded == engine and self._process is not None:
            self.ready.emit(engine)
            return True
        if not self._ensure_process():
            return False
        self.status.emit(f"Loading {engine} grammar model…")
        self._pending_load = self._send({"op": "load", "engine": engine})
        return True

    def unload(self) -> None:
        if self._process is None:
            return
        self._loaded = ""
        self._send({"op": "unload"})

    def check(self, engine: str, text: str) -> int:
        if not text.strip():
            return 0
        if not self._ensure_process():
            return 0
        return self._send({"op": "check", "engine": engine, "text": text})

    def check_batch(self, engine: str, chunks: list[dict]) -> int:
        if not chunks:
            return 0
        if not self._ensure_process():
            return 0
        return self._send({"op": "check_batch", "engine": engine, "chunks": chunks})

    def shutdown(self) -> None:
        if self._process is None:
            return
        try:
            self._process.write(b'{"op":"shutdown"}\n')
            self._process.waitForBytesWritten(200)
            self._process.terminate()
            if not self._process.waitForFinished(1200):
                self._process.kill()
                self._process.waitForFinished(400)
        except Exception:
            try:
                self._process.kill()
            except Exception:
                pass
        self._process = None
        self._loaded = ""

    def _read_stdout(self) -> None:
        if self._process is None:
            return
        self._buffer.extend(self._process.readAllStandardOutput().data())
        while True:
            index = self._buffer.find(b"\n")
            if index < 0:
                return
            line = bytes(self._buffer[:index]).decode("utf-8", "replace").strip()
            del self._buffer[: index + 1]
            if not line:
                continue
            self._handle(line)

    def _read_stderr(self) -> None:
        if self._process is None:
            return
        text = bytes(self._process.readAllStandardError().data()).decode("utf-8", "replace").strip()
        if text:
            self.status.emit(text.splitlines()[-1][:200])

    def _handle(self, line: str) -> None:
        try:
            message = json.loads(line)
        except ValueError:
            self.status.emit(line[:200])
            return
        if not message.get("ok"):
            error = str(message.get("error") or "grammar helper error")
            request_id = int(message.get("id") or 0)
            if request_id == self._pending_load:
                self._pending_load = 0
                self.failed.emit(error)
            else:
                self.error.emit(request_id, error)
            return
        if message.get("unloaded"):
            self._loaded = ""
            return
        engine = str(message.get("engine") or "")
        if "edits" in message:
            self.result.emit(int(message.get("id") or 0), engine, list(message.get("edits") or []))
            return
        self._loaded = engine
        self._pending_load = 0
        self.ready.emit(engine)

    def _on_finished(self, *_args) -> None:
        self._process = None
        self._loaded = ""
        self.failed.emit("Static grammar helper stopped")


def _make_env(values: dict[str, str]):
    from PySide6.QtCore import QProcessEnvironment

    env = QProcessEnvironment()
    for key, value in values.items():
        env.insert(key, value)
    return env
