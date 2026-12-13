# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Dr. Parth Joshi (GitHub: blacxsnow)
"""Static grammar-correction helper.

Runs under a separate Python 3.14 environment (ONNX Runtime) and speaks
newline-delimited JSON with the Qt application.

Supported engines:
- Proofbird GECToR BERT English (Apache-2.0)
- Kotoshu grammar-en-cc (Apache-2.0)
"""

from __future__ import annotations

import difflib
import gc
import importlib.util
import json
import os
import re
import sys
from pathlib import Path
from typing import Optional

WORD = re.compile(r"\w+(?:'\w+)?|[^\w\s]")
OPENING = "([{“«\""
CLOSING = ".,;:!?)]}%»”"


def data_dir() -> Path:
    base = os.environ.get("XDG_DATA_HOME")
    root = Path(base) if base else Path.home() / ".local/share"
    return root / "voxpad/tools/grammar"


def join_words(words: list[str]) -> str:
    text = re.sub(f" ([{re.escape(CLOSING)}])", r"\1", " ".join(words))
    return re.sub(f"([{re.escape(OPENING.replace(chr(34), ''))}]) ", r"\1", text)


def suggestions_from_words(original: str, corrected_words: list[str]) -> list[dict]:
    spans = [(m.group(), m.start(), m.end()) for m in WORD.finditer(original)]
    source = [w for w, _, _ in spans]
    out: list[dict] = []
    matcher = difflib.SequenceMatcher(a=source, b=corrected_words, autojunk=False)
    for op, i1, i2, j1, j2 in matcher.get_opcodes():
        if op == "equal":
            continue
        new = " ".join(corrected_words[j1:j2])
        if i1 == i2:
            # Insertion: anchor the gap after the previous word so the
            # replacement's own spacing produces natural text.
            if i1 == 0:
                start = end = 0
                if new[:1].isalnum():
                    new = new + " "
            elif i1 < len(spans):
                start = end = spans[i1 - 1][2]
                if new[:1].isalnum():
                    new = " " + new
            else:
                start = end = spans[-1][2] if spans else 0
                if new[:1].isalnum():
                    new = " " + new
        else:
            start, end = spans[i1][1], spans[i2 - 1][2]
        if start == end and not new:
            continue
        out.append({"start": start, "length": end - start, "replacement": new})
    return out


class ProofbirdEngine:
    def __init__(self, root: Path) -> None:
        quickstart = root / "quickstart.py"
        spec = importlib.util.spec_from_file_location("proofbird_quickstart", quickstart)
        if spec is None or spec.loader is None:
            raise RuntimeError("Proofbird quickstart.py is missing")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self._model = module.Gector(str(root))

    def correct(self, text: str) -> tuple[str, list[dict]]:
        corrected, suggestions = self._model.correct(text)
        return corrected, suggestions


class KotoshuEngine:
    """GECToR-style decoder for Kotoshu's static ONNX tagger."""

    def __init__(self, root: Path) -> None:
        import json as _json

        import numpy as np
        import onnxruntime as ort
        from tokenizers import Tokenizer, models, pre_tokenizers

        self._np = np
        labels = _json.loads((root / "labels.json").read_text(encoding="utf-8"))
        self.labels = [labels[str(i)] for i in range(len(labels))]
        vocab = _json.loads((root / "vocab.json").read_text(encoding="utf-8"))
        merges = []
        for line in (root / "merges.txt").read_text(encoding="utf-8").splitlines():
            if line.startswith("#"):
                continue
            parts = line.split(" ")
            if len(parts) == 2:
                merges.append((parts[0], parts[1]))
        self.tokenizer = Tokenizer(
            models.BPE(vocab=vocab, merges=merges, unk_token="<unk>", fuse_unk=True)
        )
        self.tokenizer.pre_tokenizer = pre_tokenizers.Whitespace()
        self.start = int(vocab["<s>"])
        self.end = int(vocab["</s>"])
        self.session = ort.InferenceSession(
            str(root / "gec-tagger.int8.onnx"), providers=["CPUExecutionProvider"]
        )

    def _tag(self, words: list[str]) -> list[str]:
        enc = self.tokenizer.encode(words, is_pretokenized=True)
        ids = [self.start] + enc.ids + [self.end]
        np = self._np
        logits = self.session.run(
            ["logits"],
            {
                "input_ids": np.array([ids], dtype=np.int64),
                "attention_mask": np.ones((1, len(ids)), dtype=np.int64),
            },
        )[0][0]
        word_ids = enc.word_ids
        result = ["$KEEP"] * len(words)
        for index, word_id in enumerate(word_ids):
            if word_id is None or word_id >= len(words):
                continue
            # Use the first subtoken of each word.
            if any(prev == word_id for prev in word_ids[:index]):
                continue
            result[word_id] = self.labels[int(logits[index + 1].argmax())]
        return result

    @staticmethod
    def _edit(word: str, label: str) -> tuple[str, bool]:
        """Return (replacement word, consumes_next)."""
        if label == "$KEEP":
            return word, False
        if label.startswith("$APPEND_"):
            return word + " " + label[8:], False
        if label.startswith("$REPLACE_"):
            return label[9:], False
        if label == "$DELETE":
            return "", False
        if label.startswith("$MERGE_"):
            return label[7:], True
        if label == "$TRANSFORM_CASE_CAPITALIZE":
            return word[:1].upper() + word[1:], False
        if label == "$TRANSFORM_CASE_LOWER":
            return word.lower(), False
        if label.startswith("$TRANSFORM_VERB_"):
            suffix = label[16:].lower()
            if suffix == "ing":
                if word.endswith("e") and len(word) > 2:
                    return word[:-1] + "ing", False
                return word + "ing", False
        return word, False

    def correct(self, text: str) -> tuple[str, list[dict]]:
        original_words = [m.group() for m in WORD.finditer(text)]
        words = original_words
        for _ in range(4):
            tags = self._tag(words)
            edited: list[str] = []
            index = 0
            changed = False
            while index < len(words):
                replacement, consume = self._edit(words[index], tags[index])
                if replacement != words[index]:
                    changed = True
                if replacement:
                    edited.extend(replacement.split())
                index += 2 if consume else 1
            if not changed or edited == words:
                break
            words = edited
        corrected = join_words(words)
        suggestions = suggestions_from_words(text, words)
        return corrected, suggestions


class GrammarService:
    def __init__(self) -> None:
        self.engine = None
        self.name = ""

    def load(self, name: str) -> None:
        if self.name == name and self.engine is not None:
            return
        self.engine = None
        self.name = ""
        gc.collect()
        root = data_dir() / name
        if name == "proofbird":
            self.engine = ProofbirdEngine(root)
        elif name == "kotoshu":
            self.engine = KotoshuEngine(root)
        else:
            raise ValueError(f"Unknown grammar engine: {name}")
        self.name = name

    def unload(self) -> None:
        self.engine = None
        self.name = ""
        gc.collect()

    def check(self, name: str, text: str) -> dict:
        self.load(name)
        corrected, suggestions = self.engine.correct(text)
        return {"engine": name, "corrected": corrected, "edits": suggestions}

    def check_batch(self, name: str, chunks: list[dict]) -> dict:
        self.load(name)
        edits: list[dict] = []
        for chunk in chunks:
            text = str(chunk.get("text") or "")
            offset = int(chunk.get("offset") or 0)
            if not text.strip():
                continue
            _, suggestions = self.engine.correct(text)
            for suggestion in suggestions:
                item = dict(suggestion)
                item["start"] = int(item.get("start", 0)) + offset
                edits.append(item)
        return {"engine": name, "edits": edits}


def main() -> None:
    service = GrammarService()
    for line in sys.stdin:
        if not line.strip():
            continue
        try:
            request = json.loads(line)
            op = request.get("op")
            if op == "shutdown":
                break
            if op == "load":
                service.load(str(request.get("engine") or "proofbird"))
                response = {"id": request.get("id"), "ok": True, "engine": service.name}
            elif op == "unload":
                service.unload()
                response = {"id": request.get("id"), "ok": True, "engine": "", "unloaded": True}
            elif op == "check":
                result = service.check(
                    str(request.get("engine") or "proofbird"), str(request.get("text") or "")
                )
                response = {"id": request.get("id"), "ok": True, **result}
            elif op == "check_batch":
                result = service.check_batch(
                    str(request.get("engine") or "proofbird"),
                    list(request.get("chunks") or []),
                )
                response = {"id": request.get("id"), "ok": True, **result}
            else:
                response = {"id": request.get("id"), "ok": False, "error": f"Unknown op: {op}"}
        except Exception as exc:
            response = {
                "id": request.get("id") if isinstance(request, dict) else None,
                "ok": False,
                "error": str(exc),
            }
        sys.stdout.write(json.dumps(response, ensure_ascii=False) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
