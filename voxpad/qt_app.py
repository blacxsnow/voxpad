# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Dr. Parth Joshi (GitHub: blacxsnow)
"""Qt 6 user interface for VoxPad."""

from __future__ import annotations

import logging
import re
import signal
import sys
import threading
from datetime import datetime
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QLockFile, QPoint, QSize, QTimer, QUrl, Qt, Signal, QObject
from PySide6.QtGui import (
    QAction,
    QActionGroup,
    QColor,
    QIcon,
    QKeySequence,
    QPalette,
    QShortcut,
)
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QStyle,
    QSystemTrayIcon,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from . import config as config_module
from . import models, paths, textproc
from .dictation import DictationService
from .qt_checkers import (
    Diagnostic,
    LanguageToolChecker,
    _offset_to_line_col,
    remap_diagnostics,
)
from .qt_editor import NotesEditor
from .qt_grammar import GrammarHelperClient

log = logging.getLogger(__name__)

APP_NAME = "VoxPad"
MODEL_CHOICES = [
    ("small.en", "Small English — best accuracy"),
    ("base.en", "Base English — fast"),
    ("tiny.en", "Tiny English — fastest, less accurate"),
    ("small", "Small multilingual"),
    ("medium.en", "Medium English — slowest"),
]


class DictationBridge(QObject):
    state = Signal(str)
    segment = Signal(str)
    command = Signal(str)
    level = Signal(float)
    error = Signal(str)
    status = Signal(str)


class DownloadSignals(QObject):
    progress = Signal(int, int)
    done = Signal(str)
    failed = Signal(str)


class VoxPadWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.config = config_module.load_config()
        self._quitting = False
        self._signal_received = False
        self._downloading_model: Optional[str] = None
        self._download_cancel = threading.Event()
        self._start_after_download = False
        self._lt_live_diags: list[Diagnostic] = []
        self._lt_deep_diags: list[Diagnostic] = []
        self._gec_diags: list[Diagnostic] = []
        self._lt_generation_live = 0
        self._lt_generation_deep = 0
        self._lt_live_base = (0, 0)
        self._lt_deep_base = (0, 0)
        self._deep_text = ""
        self._deep_chunks: list[dict] = []
        self._deep_waiting_lt = False
        self._deep_waiting_gec = False
        self._gec_request = 0
        self._pending_gec = False
        self._live_block = -1
        self._known_text = ""
        self._dictionary: set[str] = set()
        self._model_actions: dict[str, QAction] = {}
        self._device_actions: dict[int, QAction] = {}

        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(self._icon("voxpad"))
        self.resize(int(self.config.get("window_width", 900)), int(self.config.get("window_height", 640)))

        self.editor = NotesEditor(self.config)
        self.setCentralWidget(self._build_central())
        self.bridge = DictationBridge()
        self.service = self._build_service()
        self._build_status_bar()
        self._build_actions()
        self._build_menu()
        self._build_toolbar()
        self._build_tray()
        self._build_checkers()
        self._lt_check_timer = QTimer(self)
        self._lt_check_timer.setSingleShot(True)
        self._lt_check_timer.timeout.connect(self._check_live_paragraph)
        self._connect_editor()
        self._open_startup_file()

        self._idle_timer = QTimer(self)
        self._idle_timer.setSingleShot(True)
        self._idle_timer.timeout.connect(self._unload_idle)

        self._signal_timer = QTimer(self)
        self._signal_timer.setInterval(200)
        self._signal_timer.timeout.connect(self._poll_signal)
        self._signal_timer.start()
        self._install_signals()

        if self.live_check_action.isChecked():
            self._lt_check_timer.start(500)
        if bool(self.config.get("dictation_on_start", False)):
            QTimer.singleShot(400, self._start_dictation)

    # -- construction -------------------------------------------------------

    def _build_central(self) -> QWidget:
        central = QWidget()
        layout = QVBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.find_bar = QWidget()
        self.find_bar.setVisible(False)
        fb = QVBoxLayout(self.find_bar)
        fb.setContentsMargins(8, 6, 8, 6)
        row = QHBoxLayout()
        self.find_entry = QLineEdit()
        self.find_entry.setPlaceholderText("Find")
        self.find_entry.returnPressed.connect(lambda: self._find_next(False))
        self.find_entry.textChanged.connect(self._find_count)
        row.addWidget(self.find_entry, 1)
        self.case_check = QCheckBox("Match case")
        self.case_check.toggled.connect(self._find_count)
        row.addWidget(self.case_check)
        prev = QPushButton("Previous")
        prev.clicked.connect(lambda: self._find_next(True))
        row.addWidget(prev)
        nxt = QPushButton("Next")
        nxt.clicked.connect(lambda: self._find_next(False))
        row.addWidget(nxt)
        self.find_count = QLabel("")
        self.find_count.setMinimumWidth(90)
        row.addWidget(self.find_count)
        close = QPushButton("×")
        close.setFixedWidth(28)
        close.clicked.connect(self._close_find)
        row.addWidget(close)
        fb.addLayout(row)

        replace_row = QHBoxLayout()
        self.replace_entry = QLineEdit()
        self.replace_entry.setPlaceholderText("Replace with")
        replace_row.addWidget(self.replace_entry, 1)
        replace = QPushButton("Replace")
        replace.clicked.connect(self._replace_current)
        replace_row.addWidget(replace)
        replace_all = QPushButton("Replace all")
        replace_all.clicked.connect(self._replace_all)
        replace_row.addWidget(replace_all)
        self.replace_row_widget = QWidget()
        self.replace_row_widget.setLayout(replace_row)
        self.replace_row_widget.setVisible(False)
        fb.addWidget(self.replace_row_widget)

        self._find_shortcut = QShortcut(QKeySequence("Escape"), self)
        self._find_shortcut.activated.connect(self._close_find)

        layout.addWidget(self.find_bar)
        layout.addWidget(self.editor, 1)
        return central

    def _build_service(self) -> DictationService:
        self.bridge.state.connect(self._on_state)
        self.bridge.segment.connect(self._on_segment)
        self.bridge.command.connect(self._on_command)
        self.bridge.level.connect(self._on_level)
        self.bridge.error.connect(self._on_error)
        self.bridge.status.connect(self._on_status)
        service = DictationService(
            model_path="",
            on_state=self.bridge.state.emit,
            on_segment=self.bridge.segment.emit,
            on_command=self.bridge.command.emit,
            on_level=self.bridge.level.emit,
            on_error=self.bridge.error.emit,
            on_status=self.bridge.status.emit,
        )
        self._push_service_config(service)
        return service

    def _push_service_config(self, service: Optional[DictationService] = None) -> None:
        service = service or self.service
        if service is None:
            return
        service.configure(
            language="en",
            n_threads=int(self.config.get("n_threads", 0)),
            gpu_device=int(self.config.get("gpu_device", 0)),
            audio_device=None
            if self.config.get("audio_device") is None
            else int(self.config["audio_device"]),
            vad_aggressiveness=int(self.config.get("vad_aggressiveness", 2)),
            silence_ms=int(self.config.get("silence_ms", 700)),
            min_speech_ms=int(self.config.get("min_speech_ms", 250)),
            max_utterance_s=int(self.config.get("max_utterance_s", 20)),
            voice_commands=bool(self.config.get("voice_commands", True)),
        )

    def _build_status_bar(self) -> None:
        bar = self.statusBar()
        self.state_label = QLabel("Idle")
        self.state_label.setMinimumWidth(130)
        bar.addWidget(self.state_label)
        self.level_bar = QProgressBar()
        self.level_bar.setRange(0, 1000)
        self.level_bar.setValue(0)
        self.level_bar.setTextVisible(False)
        self.level_bar.setFixedWidth(110)
        bar.addWidget(self.level_bar)
        self.model_label = QLabel("")
        bar.addWidget(self.model_label, 1)
        self.checker_label = QLabel("")
        self.checker_label.setMinimumWidth(110)
        bar.addPermanentWidget(self.checker_label)
        self.count_label = QLabel("0 words")
        bar.addPermanentWidget(self.count_label)
        self._update_model_label()

    def _act(self, text, slot=None, shortcut=None, checkable=False, checked=None):
        action = QAction(text, self)
        if shortcut:
            action.setShortcut(QKeySequence(shortcut))
        if slot is not None:
            action.triggered.connect(slot)
        if checkable:
            action.setCheckable(True)
        if checked is not None:
            action.setChecked(bool(checked))
        return action

    def _build_actions(self) -> None:
        self.new_action = self._act("New note", self.new_note, "Ctrl+N")
        self.open_action = self._act("Open…", self.open_note, "Ctrl+O")
        self.save_action = self._act("Save", self.save_note, "Ctrl+S")
        self.save_as_action = self._act("Save as…", self.save_note_as, "Ctrl+Shift+S")
        self.quit_action = self._act("Quit", self.quit_app, "Ctrl+Q")

        self.undo_action = self._act("Undo", lambda: self.editor.undo(), "Ctrl+Z")
        self.redo_action = self._act("Redo", lambda: self.editor.redo(), "Ctrl+Shift+Z")
        self.find_action = self._act("Find…", lambda: self._open_find(False), "Ctrl+F")
        self.replace_action = self._act("Find and replace…", lambda: self._open_find(True), "Ctrl+H")

        self.start_action = self._act("Start dictation  (F9)", self.toggle_dictation, "F9")
        self.start_action.setIcon(self._icon("audio-input-microphone"))
        self.deep_check_action = self._act("Deep check selection/paragraph", self.deep_check, "Ctrl+Shift+G")
        self.deep_note_action = self._act("Deep check whole note", self.deep_check_note)
        self.engine_group = QActionGroup(self)
        self.engine_actions: dict[str, QAction] = {}
        for name, label in (
            ("proofbird", "Proofbird (static GEC)"),
            ("kotoshu", "Kotoshu (static GEC)"),
            ("languagetool", "LanguageTool only"),
        ):
            action = QAction(label, self, checkable=True)
            action.setChecked(str(self.config.get("deep_engine", "proofbird")) == name)
            action.triggered.connect(lambda _c=False, n=name: self.select_deep_engine(n))
            self.engine_group.addAction(action)
            self.engine_actions[name] = action

        self.wrap_action = self._act("Word wrap", self._toggle_wrap, checkable=True, checked=bool(self.config.get("wrap", True)))
        self.line_numbers_action = self._act("Line numbers", self._toggle_line_numbers, checkable=True, checked=bool(self.config.get("line_numbers", False)))
        self.live_check_action = self._act("Live grammar (LanguageTool)", self._toggle_live_check, checkable=True, checked=bool(self.config.get("languagetool_live", True)))
        self.idle_unload_action = self._act("Release model when idle", self._toggle_idle_unload, checkable=True, checked=int(self.config.get("model_idle_unload_s", 300) or 0) > 0)
        self.smart_punctuation_action = self._act("Smart punctuation", lambda v: self._toggle_bool("smart_punctuation", v), checkable=True, checked=bool(self.config.get("smart_punctuation", True)))
        self.normalize_numbers_action = self._act("Normalize numbers, dates and times", lambda v: self._toggle_bool("normalize_numbers", v), checkable=True, checked=bool(self.config.get("normalize_numbers", True)))
        self.voice_commands_action = self._act("Spoken commands", self._toggle_voice_commands, checkable=True, checked=bool(self.config.get("voice_commands", True)))
        self.about_action = self._act("About VoxPad", self.about)
        self.zoom_in_action = self._act("Zoom in", lambda: self._zoom(1), "Ctrl++")
        self.zoom_out_action = self._act("Zoom out", lambda: self._zoom(-1), "Ctrl+-")
        self.zoom_reset_action = self._act("Reset zoom", lambda: self._zoom(0), "Ctrl+0")

    def _build_menu(self) -> None:
        menu = self.menuBar()

        file_menu = menu.addMenu("&File")
        file_menu.addAction(self.new_action)
        file_menu.addAction(self.open_action)
        file_menu.addAction(self.save_action)
        file_menu.addAction(self.save_as_action)
        file_menu.addSeparator()
        file_menu.addAction(self.quit_action)

        edit_menu = menu.addMenu("&Edit")
        edit_menu.addAction(self.undo_action)
        edit_menu.addAction(self.redo_action)
        edit_menu.addSeparator()
        edit_menu.addAction(self.find_action)
        edit_menu.addAction(self.replace_action)

        speech_menu = menu.addMenu("&Speech")
        speech_menu.addAction(self.start_action)
        speech_menu.addSeparator()
        self.model_menu = speech_menu.addMenu("Speech model")
        self.model_group = QActionGroup(self)
        self.model_group.setExclusive(True)
        for name, label in MODEL_CHOICES:
            action = QAction(label, self, checkable=True)
            action.setData(name)
            action.triggered.connect(lambda _checked=False, n=name: self.select_model(n))
            self.model_group.addAction(action)
            self.model_menu.addAction(action)
            self._model_actions[name] = action
        self._sync_model_actions()
        self.mic_menu = speech_menu.addMenu("Microphone")
        self.mic_group = QActionGroup(self)
        self.mic_group.setExclusive(True)
        self._rebuild_device_menu()
        speech_menu.addSeparator()
        self.engine_menu = speech_menu.addMenu("Deep grammar engine")
        for action in self.engine_actions.values():
            self.engine_menu.addAction(action)
        speech_menu.addSeparator()
        speech_menu.addAction(self.idle_unload_action)

        fmt_menu = menu.addMenu("&Formatting")
        fmt_menu.addAction(self.smart_punctuation_action)
        fmt_menu.addAction(self.normalize_numbers_action)
        fmt_menu.addAction(self.voice_commands_action)

        view_menu = menu.addMenu("&View")
        view_menu.addAction(self.wrap_action)
        view_menu.addAction(self.line_numbers_action)
        view_menu.addSeparator()
        view_menu.addAction(self.live_check_action)
        view_menu.addAction(self.deep_check_action)
        view_menu.addAction(self.deep_note_action)
        view_menu.addSeparator()
        view_menu.addAction(self.zoom_in_action)
        view_menu.addAction(self.zoom_out_action)
        view_menu.addAction(self.zoom_reset_action)

        help_menu = menu.addMenu("&Help")
        help_menu.addAction(self.about_action)

    def _build_toolbar(self) -> None:
        toolbar = QToolBar("VoxPad", self)
        toolbar.setMovable(False)
        toolbar.setIconSize(QSize(20, 20))
        toolbar.addAction(self.new_action)
        toolbar.addAction(self.save_action)
        toolbar.addSeparator()
        toolbar.addAction(self.start_action)
        toolbar.addSeparator()
        toolbar.addAction(self.deep_check_action)
        toolbar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.addToolBar(toolbar)

    def _build_tray(self) -> None:
        self.tray = QSystemTrayIcon(self._tray_icon(False), self)
        self.tray.setToolTip(f"{APP_NAME} — Idle")
        tray_menu = QMenu()
        self.tray_show_action = QAction("Show VoxPad", self)
        self.tray_show_action.triggered.connect(self._show_window)
        self.tray_toggle_action = QAction("Start dictation", self)
        self.tray_toggle_action.triggered.connect(self.toggle_dictation)
        self.tray_quit_action = QAction("Quit", self)
        self.tray_quit_action.triggered.connect(self.quit_app)
        tray_menu.addAction(self.tray_show_action)
        tray_menu.addAction(self.tray_toggle_action)
        tray_menu.addSeparator()
        tray_menu.addAction(self.tray_quit_action)
        self.tray.setContextMenu(tray_menu)
        self.tray.activated.connect(self._tray_activated)
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray.show()

    def _build_checkers(self) -> None:
        self._load_dictionary()
        self.lt = LanguageToolChecker(self)
        self.lt.result.connect(self._on_lt_result)
        self.lt.error.connect(self._on_lt_error)
        self.lt.status.connect(self._on_checker_log)
        if self.live_check_action.isChecked():
            QTimer.singleShot(0, self.lt.warmup)

        self.grammar = GrammarHelperClient(Path(__file__).resolve().parent.parent, self)
        self.grammar.ready.connect(self._on_gec_ready)
        self.grammar.failed.connect(self._on_gec_failed)
        self.grammar.result.connect(self._on_gec_result)
        self.grammar.error.connect(self._on_gec_error)
        self.grammar.status.connect(self._on_checker_log)

    def _dictionary_path(self) -> Path:
        return paths.config_dir() / "dictionary.txt"

    def _load_dictionary(self) -> None:
        self._dictionary = set()
        try:
            for line in self._dictionary_path().read_text(encoding="utf-8").splitlines():
                word = line.strip().lower()
                if word and not word.startswith("#"):
                    self._dictionary.add(word)
        except OSError:
            pass

    def _add_to_dictionary(self, word: str) -> None:
        word = word.strip().strip(".,;:!?()[]{}\"'")
        if not word:
            return
        key = word.lower()
        if key in self._dictionary:
            return
        self._dictionary.add(key)
        try:
            self._dictionary_path().parent.mkdir(parents=True, exist_ok=True)
            with self._dictionary_path().open("a", encoding="utf-8") as handle:
                handle.write(word + "\n")
        except OSError:
            pass
        self._apply_diagnostics()
        self._lt_check_timer.start(250)


    # -- editor wiring ------------------------------------------------------

    def _connect_editor(self) -> None:
        self.editor.content_changed.connect(self._on_editor_changed)
        self.editor.document().contentsChange.connect(self._on_contents_change)
        self.editor.saved.connect(self._on_saved)
        self.editor.context_menu_requested.connect(self._show_context_menu)
        self.editor.cursorPositionChanged.connect(self._on_cursor_moved)

    def _open_startup_file(self) -> None:
        path = config_module.notes_file(self.config)
        self.editor.load_file(path)
        if not path.exists():
            self.editor.save_as(path)
        self.config["last_file"] = str(path)
        self._save_config()
        self._update_title()
        self._update_counts()
        if hasattr(self, "_lt_check_timer") and self.live_check_action.isChecked():
            self._lt_check_timer.start(300)

    # -- actions ------------------------------------------------------------

    def new_note(self) -> None:
        self.editor.flush_autosave()
        folder = self.editor.path.parent if self.editor.path else config_module.notes_file(self.config).parent
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        path = folder / f"notes-{stamp}.txt"
        self.editor.new_document()
        self.editor.save_as(path)
        self.config["last_file"] = str(path)
        self._save_config()
        self._update_title()
        self._update_counts()
        self._status(f"New note: {path.name}")
        self._lt_check_timer.start(300)

    def open_note(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Open note", str(self.editor.path.parent if self.editor.path else Path.home()), "Text files (*.txt *.md);;All files (*)")
        if not path:
            return
        self.editor.flush_autosave()
        self.editor.load_file(Path(path))
        self.config["last_file"] = path
        self._save_config()
        self._update_title()
        self._update_counts()
        self._lt_check_timer.start(300)

    def save_note(self) -> None:
        if self.editor.path is None:
            self.save_note_as()
            return
        self.editor.save()
        self._update_title()
        self._save_config()

    def save_note_as(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Save note as", str(self.editor.path or Path.home() / "notes.txt"), "Text files (*.txt);;All files (*)")
        if not path:
            return
        self.editor.save_as(Path(path))
        self._update_title()
        self._save_config()

    # -- dictation ----------------------------------------------------------

    def toggle_dictation(self) -> None:
        if self.service.listening:
            self.service.stop()
        else:
            self._start_dictation()

    def _start_dictation(self) -> None:
        if self._downloading_model is not None:
            self._status(f"Downloading {self._downloading_model}… please wait")
            return
        path = models.find_model(str(self.config.get("model", "small.en")))
        if path is None:
            self._prompt_download()
            return
        self._cancel_idle_unload()
        self.service.set_model_path(str(path))
        self._push_service_config()
        self.service.start()

    def _prompt_download(self) -> None:
        if self._downloading_model is not None:
            self._status(f"Already downloading {self._downloading_model}…")
            return
        name = str(self.config.get("model", "small.en"))
        size = models.KNOWN_SIZES_MB.get(name)
        answer = QMessageBox.question(
            self,
            "Download speech model",
            f"Download the “{name}” speech model" + (f" (~{size} MB)" if size else "") + "?\n\n"
            "Speech recognition runs locally; the model is stored on this machine.",
            QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel,
        )
        if answer == QMessageBox.StandardButton.Ok:
            self._start_after_download = True
            self._start_download(name)

    def _start_download(self, name: str) -> None:
        if self._downloading_model is not None:
            return
        self._downloading_model = name
        self._download_cancel.clear()
        self._status(f"Downloading model {name}…")
        signals = DownloadSignals()
        signals.progress.connect(self._download_progress)
        signals.done.connect(self._download_done)
        signals.failed.connect(self._download_failed)

        def worker() -> None:
            try:
                path = models.download_model(
                    name,
                    progress=lambda d, t: signals.progress.emit(d, t),
                    cancel=self._download_cancel,
                )
            except Exception as exc:
                signals.failed.emit(str(exc))
                return
            signals.done.emit(str(path))

        thread = threading.Thread(target=worker, daemon=True, name="voxpad-download")
        thread.start()
        self._download_signals = signals
        self._download_thread = thread

    def _download_progress(self, done: int, total: int) -> None:
        if self._quitting:
            return
        if total:
            self._status(f"Downloading model… {int(done * 100 / total)}% ({done // 1_048_576} MB)")
        else:
            self._status(f"Downloading model… {done // 1_048_576} MB")

    def _download_done(self, path: str) -> None:
        self._downloading_model = None
        if self._quitting:
            return
        self._status("Model ready")
        self.service.set_model_path(path)
        self._push_service_config()
        self._update_model_label()
        if self._start_after_download:
            self._start_after_download = False
            self._start_dictation()

    def _download_failed(self, message: str) -> None:
        self._downloading_model = None
        if self._quitting:
            return
        self._start_after_download = False
        self._status("")
        QMessageBox.critical(self, "Model download failed", message)

    def _on_state(self, state: str) -> None:
        labels = {"idle": "Idle", "loading": "Loading model…", "listening": "Listening…", "processing": "Transcribing…"}
        self.state_label.setText(labels.get(state, state.title()))
        active = state in ("loading", "listening", "processing")
        self.start_action.setText("Stop dictation  (F9)" if active else "Start dictation  (F9)")
        self.tray_toggle_action.setText("Stop dictation" if active else "Start dictation")
        self.tray.setIcon(self._tray_icon(state == "listening"))
        self.tray.setToolTip(f"{APP_NAME} — {labels.get(state, state.title())}")
        if state in ("loading", "listening", "processing"):
            self._cancel_idle_unload()
        elif state == "idle":
            self._schedule_idle_unload()
            self._update_model_label()
        if state in ("idle", "loading"):
            self.level_bar.setValue(0)
        self._update_model_label()
        color = "#26a269" if state == "listening" else "#c64600" if active else "#9aa4b2"
        self.state_label.setStyleSheet(f"color: {color}; font-weight: 600;")

    def _on_segment(self, text: str) -> None:
        cleaned = textproc.finalize_text(
            text,
            smart_punctuation=bool(self.config.get("smart_punctuation", True)),
            normalize_numbers=bool(self.config.get("normalize_numbers", True)),
            capitalize_start=False,
        )
        self.editor.insert_dictated(cleaned)
        self._update_counts()
        self._lt_check_timer.start(350)

    def _on_command(self, command: str) -> None:
        if command in ("new_line", "new_paragraph"):
            self.editor.insert_break(command)
        elif command == "new_bullet":
            self.editor.insert_bullet()
        elif command == "stop":
            self.service.stop()
        self._update_counts()
        self._lt_check_timer.start(350)

    def _on_level(self, level: float) -> None:
        self.level_bar.setValue(int(max(0.0, min(1.0, level)) * 1000))

    def _on_error(self, message: str) -> None:
        log.error("%s", message)
        QMessageBox.critical(self, "VoxPad error", message)

    def _on_status(self, message: str) -> None:
        if message:
            self.statusBar().showMessage(message, 2500)

    # -- idle model unload --------------------------------------------------

    def _cancel_idle_unload(self) -> None:
        if hasattr(self, "_idle_timer"):
            self._idle_timer.stop()

    def _schedule_idle_unload(self) -> None:
        self._cancel_idle_unload()
        seconds = int(self.config.get("model_idle_unload_s", 300) or 0)
        if seconds > 0 and self.service.model_loaded:
            self._idle_timer.start(seconds * 1000)

    def _unload_idle(self) -> None:
        if self.service.model_loaded and self.service.state == "idle":
            self.service.unload_model("idle")
            self._update_model_label()
            self._status("Model released after idle")

    def unload_now(self) -> None:
        self._cancel_idle_unload()
        if self.service.model_loaded:
            self.service.unload_model("request")
            self._update_model_label()

    # -- settings -----------------------------------------------------------

    def _toggle_bool(self, key: str, value: bool) -> None:
        self.config[key] = bool(value)
        self._save_config()

    def _toggle_wrap(self, value: bool) -> None:
        self.config["wrap"] = bool(value)
        self.editor.apply_appearance()
        self._save_config()

    def _toggle_line_numbers(self, value: bool) -> None:
        self.config["line_numbers"] = bool(value)
        self.editor.apply_appearance()
        self._save_config()

    def _toggle_live_check(self, value: bool) -> None:
        self.config["languagetool_live"] = bool(value)
        if value:
            self.lt.warmup()
            self._lt_check_timer.start(300)
        else:
            self._lt_live_diags = []
            self.lt.stop_server()
            self._apply_diagnostics()
        self._save_config()

    def _toggle_idle_unload(self, value: bool) -> None:
        self.config["model_idle_unload_s"] = 300 if value else 0
        if value:
            self._schedule_idle_unload()
        else:
            self._cancel_idle_unload()
        self._save_config()

    def _toggle_voice_commands(self, value: bool) -> None:
        self.config["voice_commands"] = bool(value)
        self._push_service_config()
        self._save_config()

    def select_model(self, name: str) -> None:
        if self._downloading_model is not None:
            self._status(f"Wait for {self._downloading_model} to finish downloading")
            self._sync_model_actions()
            return
        self.config["model"] = name
        path = models.find_model(name)
        self.service.stop()
        self.service.set_model_path(str(path) if path else "")
        self._sync_model_actions()
        self._update_model_label()
        self._save_config()

    def _sync_model_actions(self) -> None:
        current = str(self.config.get("model", "small.en"))
        for name, action in self._model_actions.items():
            action.setChecked(name == current)

    def _rebuild_device_menu(self) -> None:
        self.mic_menu.clear()
        self._device_actions.clear()
        default = QAction("System default", self, checkable=True)
        default.triggered.connect(lambda _c=False: self.select_device(-1))
        self.mic_group.addAction(default)
        self.mic_menu.addAction(default)
        self._device_actions[-1] = default
        current = self.config.get("audio_device")
        default.setChecked(current is None)
        try:
            import pyaudio

            audio = pyaudio.PyAudio()
            try:
                count = audio.get_device_count()
                for index in range(count):
                    info = audio.get_device_info_by_index(index)
                    if int(info.get("maxInputChannels") or 0) <= 0:
                        continue
                    name = str(info.get("name") or f"Device {index}")[:60]
                    action = QAction(name, self, checkable=True)
                    action.triggered.connect(lambda _c=False, i=index: self.select_device(i))
                    self.mic_group.addAction(action)
                    self.mic_menu.addAction(action)
                    self._device_actions[index] = action
                    if current is not None and int(current) == index:
                        action.setChecked(True)
            finally:
                audio.terminate()
        except Exception as exc:
            log.warning("Could not enumerate microphones: %s", exc)

    def select_device(self, index: int) -> None:
        self.config["audio_device"] = None if index < 0 else index
        self.service.stop()
        self._push_service_config()
        for idx, action in self._device_actions.items():
            action.setChecked(idx == index)
        self._save_config()

    def _zoom(self, delta: int) -> None:
        self.editor.zoom(delta)
        self._save_config()

    # -- checkers -----------------------------------------------------------

    def _check_live_paragraph(self) -> None:
        if not self.live_check_action.isChecked() or self._quitting:
            return
        block = self.editor.textCursor().block()
        text = block.text()
        if not text.strip():
            return
        if self._live_block == block.blockNumber() and self._lt_live_diags:
            return
        self._live_block = block.blockNumber()
        self._lt_live_base = (block.blockNumber(), 0)
        self._lt_generation_live = self.lt.check(text, "en-US")

    def _rebase(self, diagnostics: list[Diagnostic], base_line: int, base_col: int) -> list[Diagnostic]:
        out: list[Diagnostic] = []
        for diag in diagnostics:
            line = diag.line + base_line
            start = diag.start + (base_col if diag.line == 0 else 0)
            end = diag.end + (base_col if diag.line == 0 and diag.end < 1_000_000 else 0)
            out.append(
                Diagnostic(
                    line=line,
                    start=start,
                    end=end,
                    message=diag.message,
                    rule=diag.rule,
                    kind=diag.kind,
                    suggestions=list(diag.suggestions),
                    source=diag.source,
                    raw=diag.raw,
                )
            )
        return out

    def _word_at(self, diag: Diagnostic) -> str:
        block = self.editor.document().findBlockByNumber(diag.line)
        if not block.isValid():
            return ""
        text = block.text()
        end = len(text) if diag.end >= 1_000_000 else diag.end
        return text[max(0, diag.start) : max(0, end)].strip()

    def _filter_diagnostics(self, diagnostics: list[Diagnostic]) -> list[Diagnostic]:
        out: list[Diagnostic] = []
        for diag in diagnostics:
            if diag.kind == "spelling" and self._word_at(diag).lower() in self._dictionary:
                continue
            out.append(diag)
        # Remove exact duplicates while preserving the first source.
        seen = set()
        unique = []
        for diag in out:
            key = (diag.line, diag.start, diag.end, diag.kind, diag.message)
            if key in seen:
                continue
            seen.add(key)
            unique.append(diag)
        return unique

    def _apply_diagnostics(self) -> None:
        combined = self._filter_diagnostics(
            self._lt_live_diags + self._lt_deep_diags + self._gec_diags
        )
        self.editor.set_diagnostics(combined)
        count = len(combined)
        self.checker_label.setText(f"{count} issue{'s' if count != 1 else ''}" if count else "")

    def _on_checker_log(self, message: str) -> None:
        if message:
            self.statusBar().showMessage(message, 2500)

    # -- LanguageTool -------------------------------------------------------

    def _on_lt_result(self, generation: int, diagnostics: list) -> None:
        if generation == self._lt_generation_live:
            self._lt_live_diags = self._filter_diagnostics(
                self._rebase(diagnostics, *self._lt_live_base)
            )
            self._apply_diagnostics()
            return
        if generation == self._lt_generation_deep:
            self._lt_deep_diags = self._rebase(diagnostics, *self._lt_deep_base)
            self._deep_waiting_lt = False
            self._finish_deep()

    def _on_lt_error(self, generation: int, message: str) -> None:
        if generation == self._lt_generation_live:
            self._status(f"Live grammar: {message}")
            return
        if generation == self._lt_generation_deep:
            self._deep_waiting_lt = False
            self._finish_deep()
            QMessageBox.warning(self, "Deep check failed", message)

    # -- static GEC ---------------------------------------------------------

    def select_deep_engine(self, name: str) -> None:
        self.config["deep_engine"] = name
        for key, action in self.engine_actions.items():
            action.setChecked(key == name)
        if self._deep_waiting_gec:
            # The in-flight deep check used the previous engine; drop its GEC
            # half and keep the LanguageTool results.
            self._deep_waiting_gec = False
            self._pending_gec = False
            self._gec_request = 0
            self._gec_diags = []
            self._finish_deep()
        if name == "languagetool":
            self.grammar.unload()
        elif self.grammar.loaded_engine():
            self.grammar.load(name)
        self._status(
            "Deep grammar: LanguageTool only"
            if name == "languagetool"
            else f"Deep grammar: LanguageTool + {name.title()}"
        )
        self._save_config()

    def _on_gec_ready(self, engine: str) -> None:
        if self._pending_gec and engine == str(self.config.get("deep_engine", "proofbird")):
            self._pending_gec = False
            self._send_gec()

    def _on_gec_failed(self, message: str) -> None:
        if self._quitting:
            return
        if self._deep_waiting_gec:
            self._deep_waiting_gec = False
            self._finish_deep()
        self._status(f"Static grammar unavailable: {message}")

    def _on_gec_error(self, request_id: int, message: str) -> None:
        if request_id != self._gec_request:
            return
        self._deep_waiting_gec = False
        self._finish_deep()
        self._status(f"Static grammar error: {message}")

    def _send_gec(self) -> None:
        engine = str(self.config.get("deep_engine", "proofbird"))
        self._gec_request = self.grammar.check_batch(engine, self._deep_chunks)
        if not self._gec_request:
            self._deep_waiting_gec = False
            self._finish_deep()

    def _on_gec_result(self, request_id: int, engine: str, edits: list) -> None:
        if request_id != self._gec_request:
            return
        base_line, base_col = self._lt_deep_base
        converted: list[Diagnostic] = []
        for edit in edits:
            try:
                start = int(edit.get("start", 0))
                length = int(edit.get("length", 0))
                replacement = str(edit.get("replacement", ""))
                original = str(edit.get("original") or "")
            except Exception:
                continue
            if not replacement:
                continue
            line, column = _offset_to_line_col(self._deep_text, start)
            end_line, end_column = _offset_to_line_col(self._deep_text, start + length)
            if not original:
                original = self._deep_text[start : start + length]
            converted.append(
                Diagnostic(
                    line=line + base_line,
                    start=column + (base_col if line == 0 else 0),
                    end=(end_column + (base_col if line == 0 and end_line == line else 0))
                    if end_line == line
                    else 1_000_000,
                    message=(
                        f"Grammar: insert “{replacement.strip()}”"
                        if length == 0
                        else f"Grammar: replace “{original}” with “{replacement}”"
                    ),
                    rule="GEC",
                    kind="grammar",
                    suggestions=[replacement],
                    source=f"GEC:{engine}",
                    raw=edit,
                )
            )
        self._gec_diags = converted
        self._deep_waiting_gec = False
        self._finish_deep()

    # -- deep check ---------------------------------------------------------

    def _split_chunks(self, text: str) -> list[dict]:
        chunks: list[dict] = []
        for match in re.finditer(r"[^.!?]*[.!?]+(?:\s+|$)|[^.!?]+$", text):
            piece = match.group()
            if not piece.strip():
                continue
            offset = match.start()
            # Keep each chunk well inside the encoder limit.
            while len(piece) > 1200:
                cut = piece.rfind(" ", 0, 1200)
                if cut < 400:
                    cut = 1200
                chunks.append({"text": piece[:cut], "offset": offset})
                offset += cut
                piece = piece[cut:]
            if piece.strip():
                chunks.append({"text": piece, "offset": offset})
        return chunks or [{"text": text, "offset": 0}]

    def _start_deep(self, text: str, base_line: int, base_col: int) -> None:
        if not text.strip():
            self._status("Nothing to check")
            return
        engine = str(self.config.get("deep_engine", "proofbird"))
        self._deep_text = text
        self._deep_chunks = self._split_chunks(text)
        self._lt_deep_base = (base_line, base_col)
        self._lt_deep_diags = []
        self._gec_diags = []
        self._pending_gec = False
        self._deep_waiting_lt = True
        self._deep_waiting_gec = engine != "languagetool"
        self.deep_check_action.setEnabled(False)
        self.deep_note_action.setEnabled(False)
        self.checker_label.setText("Deep checking…")
        self._lt_generation_deep = self.lt.check(text, "en-US")
        if self._deep_waiting_gec:
            if self.grammar.loaded_engine() == engine:
                self._send_gec()
            else:
                self._pending_gec = True
                self.grammar.load(engine)

    def _finish_deep(self) -> None:
        if self._deep_waiting_lt or self._deep_waiting_gec:
            return
        self._apply_diagnostics()
        self.deep_check_action.setEnabled(True)
        self.deep_note_action.setEnabled(True)
        count = len(self._filter_diagnostics(self._lt_deep_diags + self._gec_diags))
        self._status(f"Deep check: {count} suggestion{'s' if count != 1 else ''}")

    def deep_check(self) -> None:
        cursor = self.editor.textCursor()
        if cursor.hasSelection():
            text = cursor.selectedText().replace("\u2029", "\n")
            start = cursor.selectionStart()
        else:
            block = cursor.block()
            text = block.text()
            start = block.position()
        base_block = self.editor.document().findBlock(start)
        self._start_deep(text, base_block.blockNumber(), start - base_block.position())

    def deep_check_note(self) -> None:
        self._start_deep(self.editor.toPlainText(), 0, 0)

    # -- context menu -------------------------------------------------------

    def _show_context_menu(self, position: QPoint, diagnostic: Diagnostic) -> None:
        menu = QMenu(self)
        for suggestion in diagnostic.suggestions[:8]:
            action = menu.addAction(f"Replace with: {suggestion}")
            action.triggered.connect(
                lambda _c=False, s=suggestion, d=diagnostic: self._apply_suggestion(d, s)
            )
        if diagnostic.suggestions:
            menu.addSeparator()
        if diagnostic.kind == "spelling":
            word = self._word_at(diagnostic)
            if word:
                add = menu.addAction(f'Add “{word}” to dictionary')
                add.triggered.connect(lambda _c=False, w=word: self._add_to_dictionary(w))
        if diagnostic.source.startswith("GEC"):
            ignore = menu.addAction("Ignore this suggestion")
            ignore.triggered.connect(
                lambda _c=False, d=diagnostic: self._ignore_gec(d)
            )
        menu.addAction(diagnostic.message).setEnabled(False)
        menu.exec(position)

    def _apply_suggestion(self, diagnostic: Diagnostic, suggestion: str) -> None:
        """Apply a replacement; pending underlines are remapped by the editor."""
        block = self.editor.document().findBlockByNumber(diagnostic.line)
        if not block.isValid():
            return
        block_text = block.text()
        start = max(0, min(diagnostic.start, len(block_text)))
        end = (
            len(block_text)
            if diagnostic.end >= 1_000_000
            else max(start, min(diagnostic.end, len(block_text)))
        )
        self.editor.apply_replacement(diagnostic.line, start, end, suggestion)

    def _ignore_gec(self, diagnostic: Diagnostic) -> None:
        self._gec_diags = [d for d in self._gec_diags if d is not diagnostic]
        self._apply_diagnostics()

    # -- editor callbacks ---------------------------------------------------

    def _on_contents_change(self, position: int, removed: int, added: int) -> None:
        """Keep existing underlines aligned after any document edit."""
        if self._quitting:
            return
        old_text = self._known_text
        new_text = self.editor.toPlainText()
        if (
            position < 0
            or removed < 0
            or added < 0
            or position + removed > len(old_text)
        ):
            # The document changed in a way we cannot map safely (for example
            # a full reload); drop the stale diagnostics.
            self._lt_live_diags = []
            self._lt_deep_diags = []
            self._gec_diags = []
        else:
            self._lt_live_diags = remap_diagnostics(
                self._lt_live_diags, old_text, new_text, position, removed, added
            )
            self._lt_deep_diags = remap_diagnostics(
                self._lt_deep_diags, old_text, new_text, position, removed, added
            )
            self._gec_diags = remap_diagnostics(
                self._gec_diags, old_text, new_text, position, removed, added
            )
        self._known_text = new_text
        self._apply_diagnostics()

    def _on_editor_changed(self) -> None:
        self._update_counts()
        # Anything in flight describes the old text; invalidate it so stale
        # results cannot repopulate the remapped lists.
        self._lt_generation_live = -1
        self._lt_generation_deep = -1
        self._deep_waiting_lt = False
        self._deep_waiting_gec = False
        self._pending_gec = False
        self._gec_request = 0
        self._live_block = -1
        self.deep_check_action.setEnabled(True)
        self.deep_note_action.setEnabled(True)
        self._apply_diagnostics()
        if self.live_check_action.isChecked():
            self._lt_check_timer.start(800)

    def _on_cursor_moved(self) -> None:
        block = self.editor.textCursor().blockNumber()
        if block != self._live_block and self.live_check_action.isChecked():
            self._lt_check_timer.start(250)

    def _on_saved(self, path: str) -> None:
        self._update_title()
        if self.live_check_action.isChecked():
            self._lt_check_timer.start(200)

    def _update_title(self) -> None:
        name = self.editor.path.name if self.editor.path else "Untitled"
        self.setWindowTitle(f"{name} — {APP_NAME}")

    def _update_counts(self) -> None:
        count = self.editor.word_count()
        self.count_label.setText(f"{count:,} word{'s' if count != 1 else ''}")

    def _update_model_label(self) -> None:
        name = str(self.config.get("model", "small.en"))
        if not self.service.model_loaded:
            self.model_label.setText(f"{name} · not loaded")
            return
        backend = self.service.backend if self.service.backend not in ("", "unknown") else "CPU"
        self.model_label.setText(f"{name} · {backend}")

    # -- find bar -----------------------------------------------------------

    def _open_find(self, replace: bool) -> None:
        self.find_bar.setVisible(True)
        self.replace_row_widget.setVisible(replace)
        cursor = self.editor.textCursor()
        if cursor.hasSelection():
            selected = cursor.selectedText()
            if selected and "\n" not in selected:
                self.find_entry.setText(selected)
        self.find_entry.setFocus()
        self.find_entry.selectAll()

    def _close_find(self) -> None:
        self.find_bar.setVisible(False)

    def _find_next(self, backwards: bool) -> bool:
        return self.editor.find_next(self.find_entry.text(), self.case_check.isChecked(), backwards)

    def _find_count(self) -> None:
        query = self.find_entry.text()
        if not query:
            self.find_count.setText("")
            return
        text = self.editor.toPlainText()
        flags = 0 if self.case_check.isChecked() else re.IGNORECASE
        self.find_count.setText(f"{len(re.findall(re.escape(query), text, flags))} matches")

    def _replace_current(self) -> None:
        self.editor.replace_current(
            self.find_entry.text(), self.replace_entry.text(), self.case_check.isChecked()
        )
        self._find_count()

    def _replace_all(self) -> None:
        count = self.editor.replace_all(
            self.find_entry.text(), self.replace_entry.text(), self.case_check.isChecked()
        )
        self._status(f"Replaced {count} occurrence{'s' if count != 1 else ''}")
        self._find_count()

    # -- tray / window ------------------------------------------------------

    def _show_window(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _tray_activated(self, reason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self._show_window()

    def closeEvent(self, event) -> None:
        self._save_window_state()
        if self.config.get("close_to_tray", True) and QSystemTrayIcon.isSystemTrayAvailable():
            if self.service.listening:
                self.service.stop()
            self.unload_now()
            self.hide()
            event.ignore()
            return
        self.quit_app()
        event.accept()

    def quit_app(self) -> None:
        if self._quitting:
            return
        self._quitting = True
        self._download_cancel.set()
        self._idle_timer.stop()
        if self.service.listening:
            self.service.stop()
        self.editor.flush_autosave()
        self._save_window_state()
        try:
            self.grammar.shutdown()
        except Exception:
            pass
        try:
            self.lt.shutdown()
        except Exception:
            pass
        self.service.shutdown()
        self.tray.hide()
        QApplication.instance().quit()

    def _save_window_state(self) -> None:
        if self.isVisible():
            self.config["window_width"] = self.width()
            self.config["window_height"] = self.height()
        self._save_config()

    def _save_config(self) -> None:
        try:
            config_module.save_config(self.config)
        except Exception:
            log.exception("Could not save config")

    def _poll_signal(self) -> None:
        if self._signal_received and not self._quitting:
            self._signal_received = False
            log.info("Termination signal received; shutting down cleanly")
            self.quit_app()

    def _install_signals(self) -> None:
        for signum in (signal.SIGTERM, signal.SIGINT):
            try:
                signal.signal(signum, self._on_signal)
            except Exception:
                pass
        if hasattr(signal, "SIGHUP"):
            try:
                signal.signal(signal.SIGHUP, self._on_signal)
            except Exception:
                pass

    def _on_signal(self, *_args) -> None:
        self._signal_received = True

    # -- status / misc ------------------------------------------------------

    def _status(self, message: str) -> None:
        self.statusBar().showMessage(message, 4000)

    def _tray_icon(self, listening: bool) -> QIcon:
        """Full-colour tray icon that stays visible on light and dark panels."""
        name = "voxpad-tray-active.svg" if listening else "voxpad-tray.svg"
        local = Path(__file__).resolve().parent.parent / "assets" / name
        if local.is_file():
            icon = QIcon(str(local))
            if not icon.isNull():
                return icon
        return self._icon("media-record" if listening else "audio-input-microphone")

    def _icon(self, name: str) -> QIcon:
        icon = QIcon.fromTheme(name)
        if not icon.isNull():
            return icon
        if name == "audio-input-microphone":
            return self.style().standardIcon(QStyle.StandardPixmap.SP_MediaPlay)
        if name == "media-record":
            return self.style().standardIcon(QStyle.StandardPixmap.SP_MediaStop)
        if name in ("voxpad", "accessories-text-editor"):
            local = Path(__file__).resolve().parent.parent / "assets/voxpad.svg"
            if local.is_file():
                icon = QIcon(str(local))
                if not icon.isNull():
                    return icon
        return self.style().standardIcon(QStyle.StandardPixmap.SP_FileIcon)

    def about(self) -> None:
        QMessageBox.about(
            self,
            "About VoxPad",
            "<b>VoxPad</b><br>"
            "Fast notes with local English dictation.<br><br>"
            "whisper.cpp + Vulkan, LanguageTool grammar, optional static GEC.<br>"
            "AGPL-3.0-or-later.",
        )


def _apply_dark_palette(app: QApplication) -> None:
    app.setStyle("Fusion")
    palette = QPalette()
    palette.setColor(QPalette.ColorRole.Window, QColor("#202326"))
    palette.setColor(QPalette.ColorRole.WindowText, QColor("#fcfcfc"))
    palette.setColor(QPalette.ColorRole.Base, QColor("#141618"))
    palette.setColor(QPalette.ColorRole.AlternateBase, QColor("#252a30"))
    palette.setColor(QPalette.ColorRole.Text, QColor("#fcfcfc"))
    palette.setColor(QPalette.ColorRole.Button, QColor("#2a3037"))
    palette.setColor(QPalette.ColorRole.ButtonText, QColor("#fcfcfc"))
    palette.setColor(QPalette.ColorRole.Highlight, QColor("#3daee9"))
    palette.setColor(QPalette.ColorRole.HighlightedText, QColor("#ffffff"))
    palette.setColor(QPalette.ColorRole.ToolTipBase, QColor("#2a3037"))
    palette.setColor(QPalette.ColorRole.ToolTipText, QColor("#fcfcfc"))
    app.setPalette(palette)


def main() -> int:
    paths.ensure_dirs()
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setOrganizationName("VoxPad")
    app.setDesktopFileName("voxpad")
    _apply_dark_palette(app)
    app.setStyleSheet(
        "QMenuBar { background: #202326; color: #fcfcfc; }"
        "QMenuBar::item { background: transparent; color: #fcfcfc; padding: 4px 8px; }"
        "QMenuBar::item:selected { background: #3a414a; color: #ffffff; }"
        "QMenu { background: #202326; color: #fcfcfc; }"
        "QMenu::item { background: transparent; color: #fcfcfc; padding: 5px 22px 5px 22px; }"
        "QMenu::item:selected { background: #3daee9; color: #ffffff; }"
        "QMenu::separator { background: #3a414a; height: 1px; margin: 4px 8px; }"
    )
    asset_icon = Path(__file__).resolve().parent.parent / "assets/voxpad.svg"
    app.setWindowIcon(
        QIcon(str(asset_icon))
        if asset_icon.is_file()
        else QIcon.fromTheme("accessories-text-editor")
    )

    lock = QLockFile(str(paths.state_dir() / "voxpad.lock"))
    lock.setStaleLockTime(30000)
    if not lock.tryLock(100):
        QMessageBox.warning(None, APP_NAME, "VoxPad is already running.")
        return 1

    window = VoxPadWindow()
    app.setWindowIcon(window.windowIcon())
    window.show()
    app.aboutToQuit.connect(window.quit_app)
    return app.exec()
