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
| LanguageTool | Live spelling and grammar checks | LGPL-2.1 | https://languagetool.org/ |
| Proofbird GECToR BERT | Optional static grammar correction | Apache-2.0 | https://huggingface.co/proofbird/gector-bert-en |
| Kotoshu grammar-en-cc | Optional static grammar correction | Apache-2.0 | https://huggingface.co/kotoshu/grammar-en-cc |
| ONNX Runtime | Runs the static GEC models | MIT | https://onnxruntime.ai/ |
| Hugging Face Tokenizers | Static GEC tokenization | Apache-2.0 | https://github.com/huggingface/tokenizers |
| huggingface_hub | Model download helper | Apache-2.0 | https://github.com/huggingface/huggingface_hub |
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

LanguageTool is downloaded on first use from languagetool.org; its language
data and rule packs carry their own notices included in that archive.
Proofbird (pinned revision `v2.4.0`) and Kotoshu are downloaded from Hugging
Face into `~/.local/share/voxpad/tools/grammar/`; their model cards carry the
Apache-2.0 notices. None of these artifacts are redistributed in this
repository.

## Speech models

VoxPad downloads whisper.cpp GGML models from
`https://huggingface.co/ggerganov/whisper.cpp` on demand. The models are not
part of this repository and may carry their own model-card terms; consult the
model page before redistributing them.

