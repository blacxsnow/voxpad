# Third-party components

VoxPad is licensed under **AGPL-3.0-or-later** (see `LICENSE`). It uses the
following third-party software at runtime. None of these libraries are vendored
into this repository; they are installed from system packages or PyPI.

| Component | Used for | License | Project |
|---|---|---|---|
| pywhispercpp | Python bindings for whisper.cpp | MIT | https://github.com/abdeladim-s/pywhispercpp |
| whisper.cpp | Speech recognition engine | MIT | https://github.com/ggerganov/whisper.cpp |
| webrtcvad | Voice activity detection | MIT | https://github.com/wiseman/py-webrtcvad |
| NumPy | Audio resampling / RMS | BSD-3-Clause | https://numpy.org/ |
| PyAudio / PortAudio | Microphone capture | MIT | https://people.csail.mit.edu/hubert/pyaudio/ |
| PySide6 / Qt 6 | User interface | LGPL-3.0 (PySide6), LGPL-3.0/GPL-3.0 (Qt) | https://doc.qt.io/qtforpython-6/ |
| Harper | Offline spelling and grammar (LSP) | Apache-2.0 | https://github.com/Automattic/harper |
| LanguageTool | Optional local deep grammar check | LGPL-2.1 | https://languagetool.org/ |
| Java runtime | Required only by LanguageTool | GPL-2.0-with-Classpath-exception | https://adoptium.net/ |
| requests | LanguageTool HTTP client | Apache-2.0 | https://requests.readthedocs.io/ |
| Python | Runtime | PSF-2.0 | https://python.org/ |
| whisper-vulkan-builder (git submodule) | Optional GPU build tooling | MIT | https://github.com/blacxsnow/whisper-vulkan-builder |

## Build-time only (not bundled)

`tools/whisper-vulkan-builder` invokes these while compiling the optional
Vulkan backend. They are not distributed with VoxPad:

| Component | License |
|---|---|
| CMake | BSD-3-Clause |
| GCC / libstdc++ | GPL-3.0-or-later with GCC Runtime Library Exception |
| glslc / glslang | Apache-2.0 / BSD-style |
| SPIRV-Headers | Apache-2.0 |
| Vulkan-Headers / loader | Apache-2.0 |
| patchelf | GPL-3.0-or-later |

## Checker data

Harper is downloaded as a pinned binary from its GitHub release; its built-in
dictionary and rules are part of the Harper distribution (Apache-2.0).
LanguageTool is downloaded on first deep check from languagetool.org; its
language data and rule packs carry their own notices included in that archive.
Neither is redistributed in this repository.

## Speech models

VoxPad downloads whisper.cpp GGML models from
`https://huggingface.co/ggerganov/whisper.cpp` on demand. The models are not
part of this repository and may carry their own model-card terms; consult the
model page before redistributing them.

