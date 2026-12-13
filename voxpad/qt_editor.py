# SPDX-License-Identifier: AGPL-3.0-or-later
# Copyright (C) 2026 Dr. Parth Joshi (GitHub: blacxsnow)
"""Qt notes editor: autosave, find/replace, and checker underlines."""

from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QRect, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QPainter,
    QTextCharFormat,
    QTextCursor,
    QTextDocument,
)
from PySide6.QtWidgets import QFrame, QPlainTextEdit, QWidget

from .qt_checkers import Diagnostic


def wrapped_segments(layout, start: int, end: int) -> list[tuple[object, int, int]]:
    """Split a block-relative span across the layout's visual lines.

    Returns ``(line, segment_start, segment_end)`` tuples where the offsets are
    relative to the layout's text. Empty intersections are omitted.
    """
    segments: list[tuple[object, int, int]] = []
    for index in range(layout.lineCount()):
        line = layout.lineAt(index)
        line_start = line.textStart()
        line_end = line_start + line.textLength()
        segment_start = max(start, line_start)
        segment_end = min(end, line_end)
        if segment_end > segment_start:
            segments.append((line, segment_start, segment_end))
    return segments


class DiagnosticHighlighter:
    """State holder used by the editor; formats are applied in paint_highlights."""

    def __init__(self, editor: "NotesEditor") -> None:
        self.editor = editor
        self._by_line: dict[int, list[Diagnostic]] = {}

    def set_diagnostics(self, diagnostics: list[Diagnostic]) -> None:
        by_line: dict[int, list[Diagnostic]] = {}
        for diag in diagnostics:
            by_line.setdefault(diag.line, []).append(diag)
        self._by_line = by_line
        self.editor.repaint()

    def clear(self) -> None:
        self._by_line = {}
        self.editor.repaint()

    def diagnostics_for_line(self, line: int) -> list[Diagnostic]:
        return self._by_line.get(line, [])

    def paint(self, event) -> None:
        """Paint wavy underlines for the visible viewport."""
        painter = QPainter(self.editor.viewport())
        try:
            block = self.editor.firstVisibleBlock()
            offset_y = self.editor.contentOffset().y()
            top = self.editor.blockBoundingGeometry(block).translated(self.editor.contentOffset()).top()
            while block.isValid():
                geom = self.editor.blockBoundingGeometry(block).translated(self.editor.contentOffset())
                if geom.top() > event.rect().bottom():
                    break
                if geom.bottom() >= event.rect().top():
                    line = block.blockNumber()
                    for diag in self._by_line.get(line, []):
                        self._paint_diag(painter, block, geom, diag)
                block = block.next()
        finally:
            painter.end()

    @staticmethod
    def _wavy(painter: QPainter, x: float, y: float, width: float) -> None:
        """Draw a compact zig-zag, cheaper and clearer than a full wave."""
        step = 4
        points = []
        toggle = False
        offset = 0
        while offset <= width:
            points.append((x + offset, y + (1 if toggle else 0)))
            toggle = not toggle
            offset += step
        for index in range(len(points) - 1):
            painter.drawLine(
                int(points[index][0]),
                int(points[index][1]),
                int(points[index + 1][0]),
                int(points[index + 1][1]),
            )

    def _paint_diag(self, painter: QPainter, block, geom: QRect, diag: Diagnostic) -> None:
        text = block.text()
        start = max(0, min(diag.start, len(text)))
        end = len(text) if diag.end >= 1_000_000 else max(start, min(diag.end, len(text)))
        layout = block.layout()
        if layout is None:
            return
        color = (
            QColor("#26a269")
            if diag.source.startswith("GEC")
            else QColor("#e01b24")
            if diag.kind == "spelling"
            else QColor("#1c71d8")
        )
        painter.setPen(color)
        if end == start:
            # Insertion suggestion: mark the gap with a short underline.
            for index in range(layout.lineCount()):
                line = layout.lineAt(index)
                line_start = line.textStart()
                if line_start <= start <= line_start + line.textLength():
                    x = geom.left() + line.cursorToX(start)[0]
                    y = geom.top() + line.y() + line.height() - 2
                    self._wavy(painter, x, y, 8)
                    return
            return
        # A paragraph can wrap over several visual lines; paint every
        # intersection, not just the first line.
        for line, seg_start, seg_end in wrapped_segments(layout, start, end):
            x1 = line.cursorToX(seg_start)[0]
            x2 = line.cursorToX(seg_end)[0]
            x = geom.left() + min(x1, x2)
            width = max(2, abs(x2 - x1))
            y = geom.top() + line.y() + line.height() - 2
            self._wavy(painter, x, y, width)


class LineNumberArea(QWidget):
    def __init__(self, editor: "NotesEditor") -> None:
        super().__init__(editor)
        self.editor = editor

    def sizeHint(self) -> QSize:
        return QSize(self.editor.line_number_area_width(), 0)

    def paintEvent(self, event) -> None:
        self.editor.paint_line_numbers(event)


class NotesEditor(QPlainTextEdit):
    saved = Signal(str)
    content_changed = Signal()
    context_menu_requested = Signal(object, object)  # QPoint, Diagnostic

    def __init__(self, config: dict, parent=None) -> None:
        super().__init__(parent)
        self.config = config
        self.path: Optional[Path] = None
        self._loading = False
        self._inserting = False
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.timeout.connect(self._autosave)
        self._highlighter = DiagnosticHighlighter(self)
        self._line_area = LineNumberArea(self)
        self._line_numbers = bool(config.get("line_numbers", False))
        self.blockCountChanged.connect(self._update_line_area_width)
        self.updateRequest.connect(self._update_line_area)
        self.textChanged.connect(self._on_text_changed)
        self.setStyleSheet(
            "QPlainTextEdit { selection-background-color: #3daee9; "
            "selection-color: #ffffff; }"
        )
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.apply_appearance()
        self._update_line_area_width()
        self._line_area.setVisible(self._line_numbers)

    # -- appearance ---------------------------------------------------------

    def apply_appearance(self) -> None:
        font_text = str(self.config.get("font") or "Monospace 11")
        family, _, size = font_text.rpartition(" ")
        font = QFont(family or "Monospace")
        try:
            font.setPointSize(int(size))
        except ValueError:
            font.setPointSize(11)
        self.setFont(font)
        self.setLineWrapMode(
            QPlainTextEdit.LineWrapMode.WidgetWidth
            if self.config.get("wrap", True)
            else QPlainTextEdit.LineWrapMode.NoWrap
        )
        self._line_numbers = bool(self.config.get("line_numbers", False))
        if hasattr(self, "_line_area"):
            self._line_area.setVisible(self._line_numbers)
            self._update_line_area_width()

    def set_diagnostics(self, diagnostics: list[Diagnostic]) -> None:
        self._highlighter.set_diagnostics(diagnostics)
        self.viewport().update()

    def clear_diagnostics(self) -> None:
        self._highlighter.clear()
        self.viewport().update()

    def diagnostics_for_current_block(self) -> list[Diagnostic]:
        return self._highlighter.diagnostics_for_line(self.textCursor().blockNumber())

    def diagnostic_at(self, cursor: QTextCursor) -> Optional[Diagnostic]:
        position = cursor.positionInBlock()
        line = cursor.blockNumber()
        best = None
        for diag in self._highlighter.diagnostics_for_line(line):
            end = 1_000_000 if diag.end >= 1_000_000 else diag.end
            if diag.start <= position <= end:
                if best is None or diag.start > best.start:
                    best = diag
        return best

    # -- line numbers -------------------------------------------------------

    def line_number_area_width(self) -> int:
        if not self._line_numbers:
            return 0
        digits = max(3, len(str(max(1, self.blockCount()))))
        return 10 + QFontMetrics(self.font()).horizontalAdvance("9") * digits

    def _update_line_area_width(self, *_args) -> None:
        self.setViewportMargins(self.line_number_area_width(), 0, 0, 0)

    def _update_line_area(self, rect: QRect, dy: int) -> None:
        if not self._line_numbers:
            return
        if dy:
            self._line_area.scroll(0, dy)
        else:
            self._line_area.update(0, rect.y(), self._line_area.width(), rect.height())
        if rect.contains(self.viewport().rect()):
            self._update_line_area_width()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        cr = self.contentsRect()
        self._line_area.setGeometry(QRect(cr.left(), cr.top(), self.line_number_area_width(), cr.height()))

    def paint_line_numbers(self, event) -> None:
        painter = QPainter(self._line_area)
        painter.fillRect(event.rect(), QColor("#181b1f"))
        painter.setPen(QColor("#7d8590"))
        block = self.firstVisibleBlock()
        number = block.blockNumber()
        top = self.blockBoundingGeometry(block).translated(self.contentOffset()).top()
        bottom = top + self.blockBoundingRect(block).height()
        while block.isValid() and top <= event.rect().bottom():
            if block.isVisible() and bottom >= event.rect().top():
                painter.drawText(
                    0,
                    int(top),
                    self._line_area.width() - 6,
                    int(self.blockBoundingRect(block).height()),
                    Qt.AlignmentFlag.AlignRight,
                    str(number + 1),
                )
            block = block.next()
            if not block.isValid():
                break
            top = bottom
            bottom = top + self.blockBoundingRect(block).height()
            number += 1
        painter.end()

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        self._highlighter.paint(event)

    # -- files --------------------------------------------------------------

    def load_file(self, path: Path) -> None:
        try:
            text = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            text = ""
        except UnicodeDecodeError:
            text = path.read_text(encoding="latin-1")
        self._loading = True
        try:
            self.setPlainText(text)
            self.document().setModified(False)
        finally:
            self._loading = False
        self.path = path
        self.moveCursor(QTextCursor.MoveOperation.End)
        self.saved.emit(str(path))

    def save(self) -> bool:
        if self.path is None:
            return False
        return self.save_as(self.path)

    def save_as(self, path: Path) -> bool:
        path = Path(path).expanduser()
        if not path.suffix:
            path = path.with_suffix(".txt")
        path.parent.mkdir(parents=True, exist_ok=True)
        text = self.toPlainText()
        fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
                handle.write(text)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_name, path)
        except BaseException:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise
        self.path = path
        self.config["last_file"] = str(path)
        self.document().setModified(False)
        self.saved.emit(str(path))
        return True

    def new_document(self) -> None:
        self._save_timer.stop()
        self._loading = True
        try:
            self.setPlainText("")
            self.document().setModified(False)
        finally:
            self._loading = False
        self.path = None
        self.clear_diagnostics()

    def _on_text_changed(self) -> None:
        if self._loading:
            return
        if self.config.get("autosave", True):
            self._save_timer.start(max(200, int(self.config.get("autosave_ms", 1200))))
        self.content_changed.emit()

    def _autosave(self) -> None:
        if self.path is not None and self.document().isModified():
            try:
                self.save()
            except OSError:
                pass

    def flush_autosave(self) -> None:
        self._save_timer.stop()
        if self.path is not None and self.document().isModified():
            try:
                self.save()
            except OSError:
                pass

    # -- dictation insertion ------------------------------------------------

    def insert_dictated(self, text: str) -> None:
        text = text.strip()
        if not text:
            return
        cursor = QTextCursor(self.document())
        if self.config.get("insert_mode", "end") == "cursor":
            cursor = self.textCursor()
        else:
            cursor.movePosition(QTextCursor.MoveOperation.End)
        previous = self._char_before(cursor)
        significant = self._significant_char_before(cursor)
        prefix = " " if previous and not previous.isspace() and text[:1] not in ".,!?;:)]}" else ""
        body = text
        if self.config.get("auto_capitalize", True) and (not significant or significant in ".!?\n•"):
            body = self._capitalize_first(body)
        suffix = " "
        if not self.config.get("trailing_space", True) or body.endswith((" ", "\n")):
            suffix = ""
        self._inserting = True
        cursor.insertText(prefix + body + suffix)
        self._inserting = False
        self.setTextCursor(cursor)
        self.ensureCursorVisible()

    def insert_break(self, kind: str) -> None:
        cursor = QTextCursor(self.document())
        cursor.movePosition(QTextCursor.MoveOperation.End)
        self._trim_end(cursor)
        existing = self._char_before(cursor)
        value = "\n\n" if kind == "new_paragraph" else "\n"
        if kind == "new_paragraph" and existing == "\n":
            value = "\n"
        cursor.insertText(value)
        self.setTextCursor(cursor)

    def insert_bullet(self) -> None:
        cursor = QTextCursor(self.document())
        cursor.movePosition(QTextCursor.MoveOperation.End)
        self._trim_end(cursor)
        existing = self._char_before(cursor)
        if cursor.position() > 0 and existing != "\n":
            cursor.insertText("\n")
        cursor.insertText("• ")
        self.setTextCursor(cursor)

    def _trim_end(self, cursor: QTextCursor) -> None:
        text = self.toPlainText()
        end = len(text)
        while end > 0 and text[end - 1] in " \t":
            end -= 1
        if end < len(text):
            trim = QTextCursor(self.document())
            trim.setPosition(end)
            trim.setPosition(len(text), QTextCursor.MoveMode.KeepAnchor)
            trim.removeSelectedText()
            cursor.movePosition(QTextCursor.MoveOperation.End)

    @staticmethod
    def _capitalize_first(text: str) -> str:
        for index, char in enumerate(text):
            if char.isalpha():
                return text[:index] + char.upper() + text[index + 1 :]
            if not char.isspace():
                return text
        return text

    def _char_before(self, cursor: QTextCursor) -> str:
        position = cursor.position()
        if position <= 0:
            return ""
        char = self.document().characterAt(position - 1)
        return "\n" if char == "\u2029" else char

    def _significant_char_before(self, cursor: QTextCursor) -> str:
        for position in range(cursor.position() - 1, -1, -1):
            char = self.document().characterAt(position)
            if char in ("\n", "\u2029"):
                return "\n"
            if not char.isspace():
                return char
        return ""

    # -- find / replace -----------------------------------------------------

    def find_next(self, query: str, case_sensitive: bool, backwards: bool = False) -> bool:
        if not query:
            return False
        flags = QTextDocument.FindFlag(0)
        if case_sensitive:
            flags |= QTextDocument.FindFlag.FindCaseSensitively
        if backwards:
            flags |= QTextDocument.FindFlag.FindBackward
        cursor = self.textCursor()
        found = self.document().find(query, cursor, flags)
        if found.isNull():
            cursor = QTextCursor(self.document())
            if backwards:
                cursor.movePosition(QTextCursor.MoveOperation.End)
            else:
                cursor.movePosition(QTextCursor.MoveOperation.Start)
            found = self.document().find(query, cursor, flags)
        if found.isNull():
            return False
        self.setTextCursor(found)
        self.ensureCursorVisible()
        return True

    def replace_current(self, query: str, replacement: str, case_sensitive: bool) -> bool:
        if not query:
            return False
        cursor = self.textCursor()
        selected = cursor.selectedText()
        matches = selected == query if case_sensitive else selected.lower() == query.lower()
        if not cursor.hasSelection() or not matches:
            if not self.find_next(query, case_sensitive):
                return False
            cursor = self.textCursor()
        cursor.insertText(replacement)
        self.setTextCursor(cursor)
        return self.find_next(query, case_sensitive)

    def replace_all(self, query: str, replacement: str, case_sensitive: bool) -> int:
        if not query:
            return 0
        text = self.toPlainText()
        pattern = re.compile(re.escape(query), 0 if case_sensitive else re.IGNORECASE)
        replaced, count = pattern.subn(lambda _m: replacement, text)
        if count:
            cursor = self.textCursor()
            position = cursor.position()
            self._loading = True
            try:
                self.setPlainText(replaced)
                self._loading = False
                cursor = self.textCursor()
                cursor.setPosition(min(position, len(replaced)))
                self.setTextCursor(cursor)
            finally:
                self._loading = False
            self.content_changed.emit()
        return count

    # -- misc ---------------------------------------------------------------

    def word_count(self) -> int:
        return len(re.findall(r"\b[\w'-]+\b", self.toPlainText(), re.UNICODE))

    def zoom(self, delta: int) -> None:
        font = self.font()
        if delta == 0:
            font.setPointSize(11)
        else:
            font.setPointSize(max(6, min(40, font.pointSize() + delta)))
        self.setFont(font)
        self.config["font"] = f"{font.family()} {font.pointSize()}"
        self._update_line_area_width()

    # -- context menu -------------------------------------------------------

    def contextMenuEvent(self, event) -> None:
        diagnostic = self.diagnostic_at(self.cursorForPosition(event.pos()))
        if diagnostic is not None:
            self.context_menu_requested.emit(event.globalPos(), diagnostic)
            event.accept()
            return
        super().contextMenuEvent(event)

    def apply_replacement(self, line: int, start: int, end: int, text: str) -> None:
        block = self.document().findBlockByNumber(line)
        if not block.isValid():
            return
        cursor = QTextCursor(self.document())
        cursor.setPosition(block.position() + start)
        cursor.setPosition(block.position() + end, QTextCursor.MoveMode.KeepAnchor)
        cursor.insertText(text)
        self.setTextCursor(cursor)
