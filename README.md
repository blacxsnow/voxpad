# VoxPad

A fast, single-pad notes app with **fully local English dictation**. Open it,
press **Start dictation**, talk, and the words are appended to the note. No
keyboard hooks, no text injection, no cloud.

```
┌──────────────────────────────────────────────────────────┐
│  File  Edit  Speech  Formatting  View  Help     [ Stop ] │
├──────────────────────────────────────────────────────────┤
│  Meeting notes                                            │
│  The quarterly review moved to Thursday.                  │
│                                                           │
├──────────────────────────────────────────────────────────┤
│ Listening…  ▂▄▆▂▁   small.en · 6 threads      37 words    │
└──────────────────────────────────────────────────────────┘
```

## Why this exists

Global push-to-talk helpers on Wayland often need low-level keyboard access
through `/dev/input` and `uinput`. That can interfere with AltGr composition and
makes typing special characters unreliable. VoxPad removes that layer:

- the microphone is started and stopped **inside the app** (button or `F9`),
- dictated text has exactly one destination: **this note**,
- there is no global key listener, no key grab, and no text injector.

## Features

- Single always-open note, autosaved atomically (default
  `~/Documents/VoxPad/notes.txt`).
- Local English speech-to-text with whisper.cpp (`pywhispercpp`), on CPU or
  optional Vulkan GPU.
- Streaming-friendly capture: whisper decodes the previous sentence while the
  next one is still being spoken, so dictation never stops to "think".
- VAD endpointing with `webrtcvad` (adaptive RMS fallback): ~90 ms to open an
  utterance, 700 ms of silence to close it, configurable.
- Deterministic formatting: punctuation spacing, sentence capitalization,
  conservative number/date/time/money conversion, plain-text bullets.
- Whole-utterance voice commands: `new line`/`next line`, `new paragraph`,
  `bullet point`, `stop listening`. Deletion commands are deliberately absent
  (see below).
- Qt 6 native menu bar with real side-opening submenus, and a system tray icon
  with Start/Stop and Show/Quit.
- Find/replace, undo/redo, word wrap, line numbers, zoom.
- **Harper** offline spelling + grammar underlines while you type, with
  right-click replacements, ignore, and a personal dictionary.
- Optional **LanguageTool** local deep check for the current paragraph or
  selection.
- Model picker with a one-time download from Hugging Face.
- New Note creates a timestamped file in the same folder instead of discarding
  the current one; everything autosaves.

## Requirements

Fedora 45 system packages:

```
python3-numpy python3-PyAudio portaudio
java-21-openjdk    # optional, only for LanguageTool deep checks
```

PySide6, whisper.cpp and the VAD are installed into the project venv. Harper is
downloaded by `setup.sh`; LanguageTool is downloaded lazily on the first deep
check.

Then:

```bash
git clone --recurse-submodules <this repo>
cd voxpad
./setup.sh          # creates .venv, installs pywhispercpp + webrtcvad,
                    # downloads Harper, initialises the Vulkan builder
                    # submodule, and installs the desktop entry
./bin/voxpad
```

`setup.sh` uses `venv --system-site-packages` so numpy/PyAudio come from the
system; the Qt UI, whisper.cpp and the VAD are self-contained in the venv.

## Models

Default: `small.en` (`ggml-small.en.bin`, ~466 MB, ~487 MB RAM when loaded).
Models are stored only under `~/.local/share/voxpad/models/`.

Downloads are **single-flight**: pressing Start again while a model is
downloading reuses the running job instead of starting another writer on the
same file. A truncated or still-growing file is never accepted as a model.

Change it from **Speech → Speech model**:

| Model       | Size    | Notes                                   |
|-------------|---------|-----------------------------------------|
| `tiny.en`   | ~75 MB  | fastest, weakest accuracy               |
| `base.en`   | ~142 MB | good speed/accuracy balance             |
| `small.en`  | ~466 MB | default; best accuracy that stays fast  |
| `medium.en` | ~1.5 GB | slower; only worth it on long dictation |

Missing models are downloaded on first Start into
`~/.local/share/voxpad/models/`, never sent anywhere else.

## GPU acceleration (optional)

The stock `pywhispercpp` wheel is **CPU-only**. Check what is actually loaded:

```bash
.venv/bin/python -c "from pywhispercpp.model import Model; print(Model.system_info())"
```

A CPU-only build prints only the `CPU : ...` section. For GPU support, rebuild
it with Vulkan (works on AMD, Intel and NVIDIA; no CUDA toolkit needed):

```bash
# Fedora build dependencies
sudo dnf install cmake gcc gcc-c++ glslang spirv-headers-devel vulkan-loader-devel

# 3 parallel jobs by default; keep it low on a laptop
JOBS=3 ./tools/whisper-vulkan-builder/build-vulkan.sh
```

If you cannot install the SPIRV headers system-wide, extract the RPMs and
point the script at the prefix instead:

```bash
SPIRV_PREFIX=/path/to/prefix JOBS=2 ./tools/whisper-vulkan-builder/build-vulkan.sh
```

Then choose the GPU index in `~/.config/voxpad/config.json`:

```json
"gpu_device": 1
```

`0` is the first Vulkan device. On hybrid laptops the discrete GPU is often
`1`; `vulkaninfo --summary` shows the order. The status bar reports the loaded
backend (`CPU`, `Vulkan`, …).

To go back to the CPU wheel at any time:

```bash
.venv/bin/pip install --force-reinstall --no-deps pywhispercpp==1.5.1
```

## Formatting, punctuation and commands

This layer is local, deterministic and instant; it does not use another model.
It runs on each finalized utterance before the text is appended.

**Punctuation and casing**
- collapse repeated spaces, remove spaces before `, . ; : ! ?`, fix bracket and
  quote spacing;
- capitalize sentence starts and new lines, plus standalone “i”, “i’m”, etc.;
- correct common abbreviation boundaries (`e.g.`, `i.e.`, `Mr.`, initials) so
  they are not treated as sentence ends;
- **never add a terminal period**; Whisper’s ending punctuation is preserved.

**Numbers, dates, times (conservative)**
- times: `five pm` / `5 p.m.` → `5 PM`, `five thirty pm` → `5:30 PM`;
- dates: `December thirteenth twenty twenty-six` → `December 13, 2026`;
- years: `twenty twenty-six` → `2026`, `nineteen ninety-nine` → `1999`;
- money: `five hundred rupees` / `500 rupees` → `₹500`; dollars/euros/pounds
  likewise;
- percent: `twenty percent` / `20 percent` → `20%`; `point five percent` →
  `0.5%`;
- multi-word numbers: `twenty five` → `25`, `one hundred twenty` → `120`,
  `five point two` → `5.2`;
- single number words stay words: “one idea”, “two options” are untouched;
- turn it off from **Formatting → Normalize numbers, dates and times**.

**Spoken commands** (whole utterance only, so normal speech is safe)

| Spoken | Action |
|---|---|
| `new line`, `next line`, `line break`, `newline` | line break |
| `new paragraph`, `next paragraph`, `paragraph break` | blank line |
| `bullet point`, `new bullet`, `bullet` | new `• ` item |
| `stop listening`, `stop dictation` | stop the microphone |

There is intentionally **no `delete that` / `scratch that` command**; those
phrases are too easy to trigger accidentally. Use the editor’s normal undo
(`Ctrl+Z`) or select and delete.

Notes are plain text; bullets are the Unicode `•` character, not Markdown.
Formatting and commands can be toggled under **Formatting → Smart punctuation**,
**Normalize numbers, dates and times**, and **Spoken commands**.

## Model resource lifecycle

The speech model is loaded lazily on the first Start (with a one-second silent
warm-up so the first real utterance does not pay GPU shader compilation).

It is released explicitly in these cases:

- **Model switch** — the old native context is freed before the new path is set.
- **Idle** — after `model_idle_unload_s` (default 300 s) with no dictation;
  set it to `0` (or use **Speech → Release model when idle**) to keep it resident.
- **Quit** — menu Quit or window close when there is no tray.
- **Close to tray** — the microphone is stopped; the idle timer releases the
  model, and the window can be reopened quickly (one reload).
- **`SIGTERM` / `SIGINT` / `SIGHUP`** — handled through the GLib main loop, so
  autosave, tray cleanup and model release run exactly like a normal quit.
- **Model load cancelled** — if a model finishes loading after an unload or
  shutdown, it is discarded and freed instead of being assigned.

Measured on the RTX 3050: VRAM went from 265 MB idle → 998 MB with
`small.en` → 279 MB after unload. A `SIGTERM` left the same 265 MB baseline.
Repeated load/unload cycles do not grow VRAM, and process RSS stabilizes after
the first cycle (glibc/GPU driver reserve some host pages for reuse even after
`whisper_free`).

`SIGKILL` or a hard crash cannot run cleanup; the kernel/driver reclaims the
process’s RAM and GPU memory, but no autosave or graceful tray cleanup occurs.

## Spelling and grammar

VoxPad uses two local engines:

- **Harper** (Apache-2.0, English) runs as a persistent LSP server. Diagnostics
  appear as wavy underlines:
  - red for spelling;
  - blue for grammar/style.
  Right-click an underlined span for replacements, ignore, or add to the
  personal dictionary at `~/.config/voxpad/dictionary.txt`.
- **LanguageTool** (LGPL-2.1, Java 21) is optional and runs only for **Speech →
  Deep grammar check** (or `Ctrl+Shift+G`) on the selection or current
  paragraph. Its matches use green underlines. The server starts lazily and is
  stopped after 10 idle minutes.

Nothing is sent to a network service. Harper is fast enough for paragraph
debounce; LanguageTool is intentionally on-demand because it is heavier.

## Configuration

`~/.config/voxpad/config.json`:

```json
{
  "model": "small.en",
  "audio_device": null,
  "gpu_device": 0,
  "silence_ms": 700,
  "min_speech_ms": 250,
  "max_utterance_s": 20,
  "insert_mode": "end",
  "auto_capitalize": true,
  "trailing_space": true,
  "voice_commands": true,
  "smart_punctuation": true,
  "normalize_numbers": true,
  "model_idle_unload_s": 300,
  "autosave": true,
  "autosave_ms": 1200,
  "close_to_tray": true,
  "harper_live": true,
  "harper_dialect": "American",
  "dictation_on_start": false
}
```

Most of these are editable from the menu. `insert_mode` can be `end`
(always append) or `cursor` (insert at the caret).

## Architecture

```
voxpad/
  qt_app.py       Qt 6 window, native menu bar, tray, actions, lifecycle
  qt_editor.py    QPlainTextEdit pad, autosave, find/replace, underlines
  qt_checkers.py  Harper LSP client and LanguageTool local server client
  dictation.py    PyAudio capture → webrtcvad → whisper.cpp worker
  models.py       model discovery and download
  textproc.py     punctuation/number/command post-processing
  config.py       JSON config
  paths.py        XDG paths
```

Threading: one capture thread and one decoder thread for dictation; Qt signals
marshal callbacks onto the GUI thread. Harper runs as an LSP subprocess;
LanguageTool runs as a local Java server only during deep checks. The model is
loaded lazily on first Start and released on idle, model switch, close-to-tray,
quit, or termination signals.

## Known limits

- Deterministic formatting does not invent missing commas, and it never adds a
  terminal period.
- Deletion is intentionally not a voice command.
- English-only by design (`language="en"` and `.en` models). Multilingual
  models can be selected, but the service does not expose language switching.
- CPU only in the shipped wheel; no Vulkan/CUDA backend. An optional Vulkan
  rebuild (`tools/whisper-vulkan-builder/`) moves whisper.cpp onto the GPU. On this
  Ryzen 7 7445HS, the CPU build runs `small.en` at roughly 0.4× real time for a
  6-second utterance.
- The Qt tray uses StatusNotifierItem; without a host, closing the window quits
  instead of hiding. The in-app Start button and `F9` always work.
- Harper is English-only. LanguageTool requires Java 21 and downloads ~250 MB
  on first deep check; both are optional for dictation.
- PortAudio prints `ALSA lib ... unable to open slave` on startup while it
  probes devices. They are harmless.

## Troubleshooting

- **"Could not open microphone"** — pick another device under
  **Speech → Microphone**. Some virtual/PipeWire nodes only accept 48 kHz; VoxPad
  retries native rates and resamples automatically.
- **First Start feels slow** — the first Start loads the model (~1 s); later
  starts are immediate until the idle unload timer fires.
- **Wrong words** — switch to `small.en` or `medium.en` in **Speech → Speech model**. `base.en` is faster but less accurate.
- **It transcribes background speech** — raise `vad_aggressiveness` (0–3) or
  increase `min_speech_ms` in `~/.config/voxpad/config.json`.

## License

VoxPad is licensed under **AGPL-3.0-or-later** — see `LICENSE`.

Third-party components and speech models are listed in
`THIRD_PARTY_LICENSES.md`.

Copyright (C) 2026 Dr. Parth Joshi (GitHub: blacxsnow).
