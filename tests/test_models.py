# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Dr. Parth Joshi (GitHub: blacxsnow)
"""Model download safety: concurrent callers must not write the same file."""

from __future__ import annotations

import http.server
import os
import socketserver
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from voxpad import models  # noqa: E402

PAYLOAD = b"x" * (2 * 1024 * 1024)


class _Handler(http.server.BaseHTTPRequestHandler):
    hits = 0

    def do_GET(self) -> None:  # noqa: N802
        type(self).hits += 1
        time.sleep(0.5)  # keep the first request in flight
        self.send_response(200)
        self.send_header("Content-Length", str(len(PAYLOAD)))
        self.end_headers()
        self.wfile.write(PAYLOAD)

    def log_message(self, *_args) -> None:
        pass


class ModelDownloadTests(unittest.TestCase):
    def setUp(self) -> None:
        self._old_xdg = os.environ.get("XDG_DATA_HOME")
        self._old_root = models._DOWNLOAD_ROOT
        self._tmp = tempfile.TemporaryDirectory(prefix="voxpad-model-test-")
        os.environ["XDG_DATA_HOME"] = self._tmp.name
        _Handler.hits = 0
        self._server = socketserver.TCPServer(("127.0.0.1", 0), _Handler)
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        models._DOWNLOAD_ROOT = f"http://127.0.0.1:{self._server.server_address[1]}"

    def tearDown(self) -> None:
        self._server.shutdown()
        self._server.server_close()
        models._DOWNLOAD_ROOT = self._old_root
        if self._old_xdg is None:
            os.environ.pop("XDG_DATA_HOME", None)
        else:
            os.environ["XDG_DATA_HOME"] = self._old_xdg
        self._tmp.cleanup()

    def test_concurrent_callers_download_once(self) -> None:
        results: list[Path] = []

        def worker() -> None:
            results.append(models.download_model("testmodel"))

        threads = [threading.Thread(target=worker) for _ in range(5)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=15)

        self.assertEqual(_Handler.hits, 1)
        self.assertEqual(len(results), 5)
        self.assertEqual(len({str(path) for path in results}), 1)
        self.assertEqual(results[0].stat().st_size, len(PAYLOAD))
        leftovers = [p.name for p in results[0].parent.iterdir() if "part" in p.name]
        self.assertEqual(leftovers, [])

    def test_truncated_files_are_not_accepted(self) -> None:
        directory = Path(self._tmp.name) / "voxpad" / "models"
        directory.mkdir(parents=True)
        small = directory / "ggml-base.en.bin"
        small.write_bytes(b"x" * 1024)
        self.assertFalse(models.looks_complete(small, "base.en"))
        self.assertIsNone(models.find_model("base.en"))


if __name__ == "__main__":
    unittest.main()
