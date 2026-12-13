#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Dr. Parth Joshi (GitHub: blacxsnow)
# Create/refresh VoxPad's virtualenv and register the desktop launcher.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

if ! command -v python3 >/dev/null; then
    echo "python3 is required" >&2
    exit 1
fi

# The optional Vulkan build tool lives in a submodule; fetch it if this is a
# fresh clone.
if [[ -d .git && -f .gitmodules ]]; then
    git submodule update --init --recursive || true
fi

# numpy and PyAudio are deliberately taken from the system to avoid rebuilding
# heavy wheels; PySide6 provides the Qt 6 UI.
python3 -m venv --system-site-packages .venv
.venv/bin/pip install --upgrade pip >/dev/null
.venv/bin/pip install -r requirements.txt
chmod +x bin/voxpad

# Static grammar models run in a separate Python 3.14 environment because
# onnxruntime wheels are not available for the app's Python 3.15 yet.
GRAMMAR_PYTHON="$(command -v python3.14 || true)"
if [[ -n "$GRAMMAR_PYTHON" ]]; then
    "$GRAMMAR_PYTHON" -m venv --system-site-packages .venv-grammar
    .venv-grammar/bin/pip install -q --upgrade pip
    .venv-grammar/bin/pip install -q -r requirements-grammar.txt
    .venv-grammar/bin/python scripts/fetch_grammar_models.py
else
    echo "python3.14 not found; static GEC checks will be disabled." >&2
fi

# Desktop entry (absolute paths so it works without touching PATH).
APPS="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
ICONS="${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor/scalable/apps"
mkdir -p "$APPS" "$ICONS"
cp assets/voxpad.svg "$ICONS/voxpad.svg"
cat > "$APPS/voxpad.desktop" <<EOF
[Desktop Entry]
Version=1.0
Type=Application
Name=VoxPad
Comment=Fast notes with local English dictation, spelling and grammar checking
Exec=$ROOT/bin/voxpad
Icon=voxpad
Terminal=false
Categories=Utility;
Keywords=notes;dictation;speech;voice;offline;whisper;grammar;spelling;
StartupNotify=true
EOF
command -v update-desktop-database >/dev/null && update-desktop-database "$APPS" || true

echo
echo "VoxPad installed."
echo "  Run:      $ROOT/bin/voxpad"
echo "  Desktop:  VoxPad (in your application launcher)"
echo "  Models:   ${XDG_DATA_HOME:-$HOME/.local/share}/voxpad/models"
echo "  Grammar:  ${XDG_DATA_HOME:-$HOME/.local/share}/voxpad/tools/grammar"
echo
echo "If the 'small.en' model is absent, Start dictation offers a one-time download."
echo "LanguageTool downloads ~250 MB on first use (Java 17+ required)."
echo "Static grammar uses the Python 3.14 helper in .venv-grammar."
