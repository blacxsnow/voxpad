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

# Harper: offline spelling + grammar (Apache-2.0). Pinned and checksummed.
HARPER_VERSION=3.4.0
HARPER_TOOLS="${XDG_DATA_HOME:-$HOME/.local/share}/voxpad/tools/harper"
mkdir -p "$HARPER_TOOLS"
fetch_harper() {
    local asset="$1" sha="$2"
    local archive="$HARPER_TOOLS/.$asset.tar.gz"
    if [[ -x "$HARPER_TOOLS/${asset%-x86_64-unknown-linux-gnu.tar.gz}" ]]; then
        return
    fi
    command -v curl >/dev/null || { echo "curl is required to install Harper" >&2; return; }
    curl -fsSL -o "$archive" \
        "https://github.com/Automattic/harper/releases/download/v${HARPER_VERSION}/${asset}"
    echo "${sha}  ${archive}" | sha256sum -c - >/dev/null
    tar xzf "$archive" -C "$HARPER_TOOLS"
    rm -f "$archive"
}
fetch_harper "harper-cli-x86_64-unknown-linux-gnu.tar.gz" \
    "7e6770372e3cb8add29c7923c0c2b8bec95ccb43fcbb5eadf7684caa53c2b98b"
fetch_harper "harper-ls-x86_64-unknown-linux-gnu.tar.gz" \
    "d80ca6f932ee04e9bebf41b9089cad472a64978ed45d7e01283d872346e6ed70"
chmod +x "$HARPER_TOOLS/harper-cli" "$HARPER_TOOLS/harper-ls" 2>/dev/null || true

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
echo "  Harper:   $HARPER_TOOLS"
echo
echo "If the 'small.en' model is absent, Start dictation offers a one-time download."
echo "LanguageTool deep checks download ~250 MB on first use (Java 17+ required)."
