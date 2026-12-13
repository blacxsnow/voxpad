# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Dr. Parth Joshi (GitHub: blacxsnow)
"""Local, English-only dictation engine.

Design goals:
- No keyboard hooks, no `/dev/input`, no text injection. The caller decides
  where text goes.
- Self-contained runtime: PyAudio for capture, webrtcvad (with an RMS
  fallback) for endpointing, pywhispercpp for decoding.
- Bounded latency on CPU: one utterance is decoded at a time while capture
  continues, so speech is never dropped while the previous sentence decodes.
"""

from __future__ import annotations

import collections
import gc
import logging
import os
import queue
import re
import threading
from pathlib import Path
from typing import Callable, Optional

import numpy as np

log = logging.getLogger(__name__)

SAMPLE_RATE = 16000
FRAME_MS = 30

# Frames of audio kept before speech is detected, so the first phoneme is not
# clipped by the VAD look-ahead.
PREROLL_FRAMES = 10  # 300 ms
START_FRAMES = 3  # 90 ms of speech to open an utterance
TAIL_KEEP_FRAMES = 4  # 120 ms of trailing silence kept for context
RMS_THRESHOLD = 500.0  # int16 fallback when webrtcvad is unavailable

# whisper.cpp occasionally emits placeholders instead of words. These checks
# are intentionally broad: they only reject a whole segment that contains no
# usable prose.
_BRACKETED = re.compile(r"^\[[^\]]{0,48}\]$")
_MUSIC_ONLY = re.compile(r"^[\s\u2669-\u266f]+$")
_PUNCTUATION_ONLY = re.compile(r"^[^\w]+$", re.UNICODE)


_COMMANDS = {
    "new paragraph": "new_paragraph",
    "next paragraph": "new_paragraph",
    "paragraph break": "new_paragraph",
    "new line": "new_line",
    "next line": "new_line",
    "line break": "new_line",
    "newline": "new_line",
    "bullet point": "new_bullet",
    "new bullet": "new_bullet",
    "bullet": "new_bullet",
    "stop listening": "stop",
    "stop dictation": "stop",
}

StateCallback = Callable[[str], None]
TextCallback = Callable[[str], None]
LevelCallback = Callable[[float], None]
ErrorCallback = Callable[[str], None]
CommandCallback = Callable[[str], None]
StatusCallback = Callable[[str], None]


def filter_non_speech(text: str) -> str:
    """Drop whisper.cpp hallucination tokens and whitespace-only output."""
    probe = text.strip()
    if not probe:
        return ""
    if _BRACKETED.match(probe) or _MUSIC_ONLY.match(probe):
        return ""
    if _PUNCTUATION_ONLY.match(probe):
        return ""
    useful = sum(1 for char in probe if char.isalnum() or char in ".,!?-'\"")
    if useful / len(probe) < 0.25:
        return ""
    return probe


def normalize_text(text: str) -> str:
    """Collapse whisper's whitespace without flattening punctuation."""
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    return text.strip()


def match_command(text: str) -> Optional[str]:
    from .textproc import normalize_command_text

    return _COMMANDS.get(normalize_command_text(text))


def _rms(frame: bytes) -> float:
    samples = np.frombuffer(frame, dtype=np.int16)
    if samples.size == 0:
        return 0.0
    values = samples.astype(np.float32)
    return float(np.sqrt(np.mean(values * values)))


def _downmix(frame: bytes, channels: int) -> bytes:
    if channels <= 1:
        return frame
    samples = np.frombuffer(frame, dtype=np.int16)
    usable = (samples.size // channels) * channels
    if usable == 0:
        return b""
    mixed = samples[:usable].reshape(-1, channels).mean(axis=1).astype(np.int16)
    return mixed.tobytes()


def _resample_float(samples: np.ndarray, source_rate: int, target_rate: int) -> np.ndarray:
    if source_rate == target_rate or samples.size == 0:
        return samples.astype(np.float32, copy=False)
    count = max(1, int(round(samples.size * target_rate / source_rate)))
    old_positions = np.arange(samples.size, dtype=np.float64)
    new_positions = np.linspace(0, samples.size - 1, count)
    return np.interp(new_positions, old_positions, samples).astype(np.float32)


def _resample_int16(frame: bytes, source_rate: int, target_rate: int) -> bytes:
    samples = np.frombuffer(frame, dtype=np.int16).astype(np.float32)
    resampled = _resample_float(samples, source_rate, target_rate)
    return np.clip(resampled, -32768, 32767).astype(np.int16).tobytes()


class DictationService:
    """Capture + VAD + whisper.cpp, driven by start()/stop()."""

    def __init__(
        self,
        model_path: str = "",
        on_state: Optional[StateCallback] = None,
        on_segment: Optional[TextCallback] = None,
        on_command: Optional[CommandCallback] = None,
        on_level: Optional[LevelCallback] = None,
        on_error: Optional[ErrorCallback] = None,
        on_status: Optional[StatusCallback] = None,
    ) -> None:
        self._model_path = model_path
        self._on_state = on_state or (lambda _state: None)
        self._on_segment = on_segment or (lambda _text: None)
        self._on_command = on_command or (lambda _command: None)
        self._on_level = on_level or (lambda _level: None)
        self._on_error = on_error or (lambda _message: None)
        self._on_status = on_status or (lambda _message: None)

        self._model = None
        self._model_lock = threading.Lock()
        self._model_epoch = 0
        self._closing = False
        self._backend = "unknown"
        self._state = "idle"
        self._state_lock = threading.Lock()

        self._record = threading.Event()
        self._session_thread: Optional[threading.Thread] = None
        self._worker_thread: Optional[threading.Thread] = None
        self._audio_queue: "queue.Queue[Optional[np.ndarray]]" = queue.Queue()
        self._worker_started = False

        # Live settings, updated from the UI.
        self.language = "en"
        self.n_threads = 0
        self.gpu_device = 0
        self.audio_device: Optional[int] = None
        self.vad_aggressiveness = 2
        self.silence_ms = 700
        self.min_speech_ms = 250
        self.max_utterance_s = 20
        self.voice_commands = True

    # -- public API ---------------------------------------------------------

    @property
    def state(self) -> str:
        with self._state_lock:
            return self._state

    @property
    def listening(self) -> bool:
        """True only while the microphone is actually open for a session."""
        return self._record.is_set()

    @property
    def backend(self) -> str:
        """Acceleration backend reported by the loaded whisper.cpp library."""
        return self._backend

    @property
    def model_loaded(self) -> bool:
        with self._model_lock:
            return self._model is not None

    def unload_model(self, reason: str = "idle") -> bool:
        """Free the native whisper context (RAM and GPU buffers).

        Waits for an in-flight transcription to finish, then drops the last
        reference so pywhispercpp's ``Model.__del__`` calls ``whisper_free``.
        Returns True if a model was actually unloaded.
        """
        with self._model_lock:
            self._model_epoch += 1
            model = self._model
            self._model = None
            self._backend = "unknown"
        if model is None:
            return False
        # Drop the reference and collect now rather than at interpreter exit.
        del model
        gc.collect()
        self._trim_allocator()
        log.info("Speech model unloaded (%s)", reason)
        return True

    @staticmethod
    def _trim_allocator() -> None:
        """Return freed glibc arenas to the OS when possible (Linux best-effort)."""
        try:
            import ctypes

            ctypes.CDLL("libc.so.6").malloc_trim(0)
        except Exception:
            pass

    def set_model_path(self, path: str) -> None:
        """Switch models. The old native context is freed before the swap."""
        if path == self._model_path:
            return
        self.unload_model("model change")
        self._model_path = path

    def configure(self, **values: object) -> None:
        for key, value in values.items():
            if hasattr(self, key):
                setattr(self, key, value)

    def start(self) -> bool:
        if self._record.is_set() or self.state in ("loading", "listening"):
            return True
        if not self._model_path:
            self._on_error("No speech model configured.")
            return False
        session = self._session_thread
        if session is not None and session.is_alive():
            # A previous stop() is still flushing its tail; do not open a
            # second capture stream on the same device.
            return False
        self._record.set()
        self._ensure_worker()
        self._session_thread = threading.Thread(
            target=self._run_session, daemon=True, name="voxpad-capture"
        )
        self._session_thread.start()
        return True

    def stop(self) -> None:
        if not self._record.is_set():
            if self.state in ("loading", "listening", "processing"):
                self._set_state("idle")
                self._on_level(0.0)
            return
        self._record.clear()
        self._on_level(0.0)
        session = self._session_thread
        if session is not None and session.is_alive() and session is not threading.current_thread():
            # The capture loop wakes on the next 30 ms frame and flushes any
            # in-progress utterance; wait briefly so a quick Start cannot
            # overlap two capture sessions on the same microphone.
            session.join(timeout=0.8)
        # If nothing is queued the worker will never fire; settle immediately.
        if self._audio_queue.empty():
            self._set_state("idle")
        else:
            self._set_state("processing")

    def shutdown(self) -> None:
        self._closing = True
        self._record.clear()
        if self._worker_started:
            self._audio_queue.put(None)
        session = self._session_thread
        worker = self._worker_thread
        if session is not None and session.is_alive():
            session.join(timeout=5.0)
        if worker is not None and worker.is_alive():
            worker.join(timeout=5.0)
        if (session is None or not session.is_alive()) and (
            worker is None or not worker.is_alive()
        ):
            self.unload_model("shutdown")
        else:
            # A long decode is still inside the native context. Do not free
            # underneath it; process exit lets the OS reclaim GPU/RAM.
            log.warning("Decoder still busy at shutdown; leaving model to the OS")

    # -- state / callbacks --------------------------------------------------

    def _set_state(self, state: str) -> None:
        with self._state_lock:
            if self._state == state:
                return
            self._state = state
        try:
            self._on_state(state)
        except Exception:
            log.exception("state callback failed")

    def _emit_segment(self, text: str) -> None:
        try:
            self._on_segment(text)
        except Exception:
            log.exception("segment callback failed")

    def _emit_command(self, command: str) -> None:
        try:
            self._on_command(command)
        except Exception:
            log.exception("command callback failed")

    def _emit_error(self, message: str) -> None:
        log.error("%s", message)
        self._set_state("idle")
        try:
            self._on_error(message)
        except Exception:
            log.exception("error callback failed")

    def _emit_status(self, message: str) -> None:
        try:
            self._on_status(message)
        except Exception:
            log.exception("status callback failed")

    # -- model --------------------------------------------------------------

    def _thread_count(self) -> int:
        if self.n_threads and self.n_threads > 0:
            return int(self.n_threads)
        return max(1, min(6, os.cpu_count() or 1))

    def _load_model(self):
        from pywhispercpp.model import Model

        with self._model_lock:
            if self._closing:
                return None
            epoch = self._model_epoch

        log.info("Loading whisper.cpp model: %s", self._model_path)
        kwargs = dict(
            n_threads=self._thread_count(),
            language=self.language,
            print_progress=False,
            print_realtime=False,
            print_timestamps=False,
            redirect_whispercpp_logs_to=os.devnull,
        )
        context_params: dict[str, object] = {"use_gpu": True}
        try:
            context_params["gpu_device"] = max(0, int(self.gpu_device))
        except (TypeError, ValueError):
            pass
        kwargs["context_params"] = context_params
        model = Model(self._model_path, **kwargs)
        try:
            info = Model.system_info()
            try:
                maps = Path("/proc/self/maps").read_text(errors="ignore")
            except OSError:
                maps = ""
            if "libggml-vulkan" in maps:
                backend = "Vulkan"
            elif "libggml-cuda" in maps:
                backend = "CUDA"
            elif "VULKAN" in info.upper():
                backend = "Vulkan"
            elif "CUDA" in info.upper():
                backend = "CUDA"
            else:
                backend = "CPU"
            log.info("whisper backend: %s | %s", backend, info.strip())
        except Exception:
            backend = "unknown"

        # First GPU inference compiles shaders (seconds on NVIDIA). Do it on
        # silence now, while the UI already says "Loading model…", so the
        # user's first real utterance is not the one paying that cost.
        try:
            warmup = np.zeros(SAMPLE_RATE, dtype=np.float32)
            model.transcribe(warmup, language=self.language)
        except Exception:
            log.debug("Warm-up transcription failed", exc_info=True)

        with self._model_lock:
            if self._closing or epoch != self._model_epoch:
                # An unload/close happened while this model was being built.
                log.info("Discarding model loaded after unload/close")
                stale = model
                self._model = None
                self._backend = "unknown"
            else:
                stale = self._model
                self._model = model
                self._backend = backend
        if stale is not None:
            del stale
            gc.collect()
        if self._closing or epoch != self._model_epoch:
            del model
            gc.collect()
            self._trim_allocator()
            return None
        log.info("Model loaded (%s threads, %s)", self._thread_count(), self._backend)
        return model

    # -- capture ------------------------------------------------------------

    def _run_session(self) -> None:
        stream = None
        audio = None
        capture_rate = SAMPLE_RATE
        channels = 1
        try:
            if not self.model_loaded:
                self._set_state("loading")
                self._emit_status("Loading speech model…")
                try:
                    loaded = self._load_model()
                except Exception as exc:
                    self._emit_error(f"Could not load speech model: {exc}")
                    return
                if loaded is None or self._closing or not self._record.is_set():
                    self._set_state("idle")
                    return
                self._emit_status("")

            import pyaudio

            audio = pyaudio.PyAudio()
            try:
                stream, capture_rate, channels = self._open_input(audio, pyaudio)
            except Exception as exc:
                self._emit_error(f"Could not open microphone: {exc}")
                return

            log.info("Microphone open: %d Hz, %d channel(s)", capture_rate, channels)
            self._set_state("listening")
            self._capture_loop(stream, capture_rate, channels)
        except Exception as exc:
            log.exception("Capture session failed")
            self._emit_error(f"Microphone error: {exc}")
        finally:
            if stream is not None:
                try:
                    stream.stop_stream()
                    stream.close()
                except Exception:
                    pass
            if audio is not None:
                try:
                    audio.terminate()
                except Exception:
                    pass
            self._on_level(0.0)
            if self._audio_queue.empty():
                self._set_state("idle")

    def _device_default_rate(self, audio, pyaudio) -> int:
        try:
            if self.audio_device is None:
                info = audio.get_default_input_device_info()
            else:
                info = audio.get_device_info_by_index(int(self.audio_device))
            return int(round(float(info.get("defaultSampleRate") or 0)))
        except Exception:
            return 0

    def _open_input(self, audio, pyaudio):
        """Open the microphone at a rate/width it actually supports.

        PipeWire exposes many devices only at 44.1/48 kHz; asking PortAudio
        for 16 kHz then fails with "Invalid sample rate". Capture at a native
        rate and resample the utterance before decoding instead.
        """
        default_rate = self._device_default_rate(audio, pyaudio)
        rates = [SAMPLE_RATE]
        for candidate in (default_rate, 48000, 44100, 32000):
            if candidate and candidate not in rates:
                rates.append(candidate)

        last_error: Optional[Exception] = None
        for channels in (1, 2):
            for rate in rates:
                frames_per_buffer = max(1, int(rate * FRAME_MS / 1000))
                try:
                    stream = audio.open(
                        format=pyaudio.paInt16,
                        channels=channels,
                        rate=rate,
                        input=True,
                        frames_per_buffer=frames_per_buffer,
                        input_device_index=self.audio_device,
                    )
                    return stream, rate, channels
                except Exception as exc:
                    last_error = exc
        raise last_error or RuntimeError("no usable input format")

    def _capture_loop(self, stream, capture_rate: int, channels: int) -> None:
        try:
            from .vad import Vad

            vad = Vad(int(self.vad_aggressiveness))
        except Exception:
            vad = None

        frame_samples = max(1, int(capture_rate * FRAME_MS / 1000))
        frame_bytes = frame_samples * channels * 2
        vad_rate = capture_rate if capture_rate in (8000, 16000, 32000, 48000) else SAMPLE_RATE

        silence_frames = max(3, int(self.silence_ms / FRAME_MS))
        max_frames = max(silence_frames, int(self.max_utterance_s * 1000 / FRAME_MS))
        min_frames = max(1, int(self.min_speech_ms / FRAME_MS))

        preroll: "collections.deque[bytes]" = collections.deque(maxlen=PREROLL_FRAMES)
        voiced_run = 0
        unvoiced_run = 0
        active = False
        frames: list[bytes] = []
        level_tick = 0

        def is_speech(frame: bytes) -> bool:
            if vad is None:
                return _rms(frame) > RMS_THRESHOLD
            try:
                probe = frame
                if vad_rate != capture_rate:
                    probe = _resample_int16(frame, capture_rate, vad_rate)
                return vad.is_speech(probe, vad_rate)
            except Exception:
                return _rms(frame) > RMS_THRESHOLD

        while self._record.is_set():
            try:
                data = stream.read(frame_samples, exception_on_overflow=False)
            except Exception as exc:
                if self._record.is_set():
                    self._emit_error(f"Microphone read failed: {exc}")
                break
            if not data or len(data) < frame_bytes:
                continue
            frame = _downmix(bytes(data[:frame_bytes]), channels)

            level_tick += 1
            if level_tick >= 3:
                level_tick = 0
                self._on_level(min(1.0, _rms(frame) / 3500.0))

            speech = is_speech(frame)
            if not active:
                preroll.append(frame)
                voiced_run = voiced_run + 1 if speech else 0
                if voiced_run >= START_FRAMES:
                    active = True
                    frames = list(preroll)
                    unvoiced_run = 0
                    voiced_run = 0
                    preroll.clear()
                continue

            frames.append(frame)
            unvoiced_run = 0 if speech else unvoiced_run + 1
            if unvoiced_run >= silence_frames or len(frames) >= max_frames:
                self._finalize(frames, unvoiced_run, min_frames, capture_rate)
                active = False
                frames = []
                unvoiced_run = 0
                voiced_run = 0

        if active:
            self._finalize(frames, unvoiced_run, min_frames, capture_rate)

    def _finalize(
        self, frames: list[bytes], trailing_silence: int, min_frames: int, capture_rate: int
    ) -> None:
        if trailing_silence > 0:
            keep = min(trailing_silence, TAIL_KEEP_FRAMES)
            frames = frames[: len(frames) - trailing_silence + keep]
        if len(frames) < min_frames:
            return
        raw = b"".join(frames)
        samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
        if capture_rate != SAMPLE_RATE:
            samples = _resample_float(samples, capture_rate, SAMPLE_RATE)
        log.info("Utterance queued: %.2fs", len(samples) / SAMPLE_RATE)
        self._audio_queue.put(samples)
        self._set_state("processing")

    # -- decoding -----------------------------------------------------------

    def _ensure_worker(self) -> None:
        if self._worker_started:
            return
        self._worker_started = True
        self._worker_thread = threading.Thread(
            target=self._decode_loop, daemon=True, name="voxpad-decoder"
        )
        self._worker_thread.start()

    def _decode_loop(self) -> None:
        while True:
            samples = self._audio_queue.get()
            if samples is None:
                return
            try:
                text = self._transcribe(samples)
            except Exception as exc:
                log.exception("Transcription failed")
                self._emit_status(f"Transcription failed: {exc}")
                text = ""
            if text:
                command = match_command(text) if self.voice_commands else None
                if command:
                    self._emit_command(command)
                else:
                    self._emit_segment(text)
            if self._audio_queue.empty():
                if self._record.is_set():
                    self._set_state("listening")
                else:
                    self._set_state("idle")
                    self._on_level(0.0)

    def _transcribe(self, samples: np.ndarray) -> str:
        with self._model_lock:
            model = self._model
            if model is None:
                return ""
            segments = model.transcribe(samples, language=self.language)
        parts: list[str] = []
        for segment in segments:
            text = getattr(segment, "text", "") or ""
            cleaned = filter_non_speech(text)
            if cleaned:
                parts.append(normalize_text(cleaned))
        text = normalize_text(" ".join(parts))
        if text:
            log.info("Transcribed: %s", text)
        return text
