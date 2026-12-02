"""An editable directory and a generated filename presented as one output path."""

from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import QEvent, QSize, Qt
from PySide6.QtGui import QPainter, QPalette
from PySide6.QtWidgets import QApplication, QHBoxLayout, QLabel, QLayout, QLineEdit, QSizePolicy, QToolButton, QWidget

from ..i18n import tr
from .design.tokens import COMFORTABLE as M


class _PathSegment(QLineEdit):
    """Use native editing and selection, with a compact path when unfocused."""

    def __init__(self, elide: Qt.TextElideMode) -> None:
        super().__init__()
        self.elide = elide
        self.display_prefix: str | None = None
        self.setFrame(False)

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt API
        if self.hasFocus():
            super().paintEvent(event)
            return
        text = self.text() if self.display_prefix is None else self.display_prefix
        painter = QPainter(self)
        self.style().drawItemText(
            painter, self.contentsRect(), Qt.AlignLeft | Qt.AlignVCenter | Qt.TextSingleLine,
            self.palette(), self.isEnabled(), self.fontMetrics().elidedText(text, self.elide, self.width()),
            QPalette.ColorRole.Text,
        )


class OutputPathField(QWidget):
    def __init__(self, directory: str) -> None:
        super().__init__()
        self.setObjectName("outputPath")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.directory = _PathSegment(Qt.TextElideMode.ElideLeft)
        self.directory.setObjectName("outputDirectory")
        self.directory.setAccessibleName(tr("输出到"))
        self.directory.setText(directory)
        self.directory.setPlaceholderText(str(Path.home()))
        self.filename = _PathSegment(Qt.TextElideMode.ElideMiddle)
        self.filename.setObjectName("outputFilename")
        self.filename.setAccessibleName(tr("文件名"))
        self.filename.setReadOnly(True)
        self.filename.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self._separator = QLabel()
        self.browse = QToolButton()
        self.browse.setObjectName("browseOutput")
        self.browse.setAccessibleName(tr("选择输出文件夹"))
        self.browse.setToolTip(self.browse.accessibleName())
        self.browse.setFixedWidth(M.control_height)
        self.browse.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._full_path = ""
        row = QHBoxLayout(self)
        row.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        row.setContentsMargins(M.space_sm, 0, 0, 0)
        row.setSpacing(0)
        row.addWidget(self.directory)
        row.addWidget(self._separator)
        row.addWidget(self.filename, 1)
        row.addWidget(self.browse)
        self.directory.installEventFilter(self)
        for edit in (self.directory, self.filename):
            edit.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            edit.customContextMenuRequested.connect(lambda pos, e=edit: self._context_menu(e, pos))

    def set_target(self, target: Path) -> None:
        full = str(target)
        if full != self._full_path:
            self._full_path = full
            self.setToolTip(full)
            self.set_conflict(False)
            self.directory.display_prefix = full.removesuffix(target.name) or "." + os.sep
            if self.filename.text() != target.name:
                self.filename.setText(target.name)
            self.directory.update()
        self._fit_directory()

    def set_conflict(self, conflict: bool) -> None:
        if bool(self.property("conflict")) != conflict:
            self.setProperty("conflict", conflict)
            self.style().unpolish(self)
            self.style().polish(self)
            self.update()

    def _context_menu(self, edit, pos) -> None:
        menu = edit.createStandardContextMenu()
        menu.addSeparator()
        menu.addAction(tr("复制完整路径"), lambda: QApplication.clipboard().setText(self._full_path))
        menu.exec(edit.mapToGlobal(pos))
        menu.deleteLater()

    def _fit_directory(self) -> None:
        editing = self.directory.hasFocus()
        if editing:
            raw = self.directory.text() or self.directory.placeholderText()
            # os.path.join also handles drive-relative paths and separators already present.
            separator = os.path.join(raw, "")[len(raw):]
            wanted = self.directory.fontMetrics().horizontalAdvance(raw) + M.control_height + M.space_xs
        else:
            separator = ""
            wanted = self.directory.fontMetrics().horizontalAdvance(self.directory.display_prefix or "")
        self._separator.setText(separator)
        self._separator.setVisible(bool(separator))
        separator_width = self._separator.sizeHint().width() if separator else 0
        room = max(0, self.contentsRect().width() - M.space_sm - self.browse.width() - separator_width)
        filename_width = self.filename.fontMetrics().horizontalAdvance(self.filename.text()) + M.space_xs
        self.directory.setFixedWidth(min(wanted, room - min(filename_width, 2 * room // 3)))

    def sizeHint(self) -> QSize:  # noqa: N802 - Qt API
        hint = super().sizeHint()
        hint.setWidth(24 * self.fontMetrics().averageCharWidth() + self.browse.width() + M.space_md)
        return hint

    def minimumSizeHint(self) -> QSize:  # noqa: N802 - Qt API
        hint = self.sizeHint()
        hint.setWidth(8 * self.fontMetrics().averageCharWidth() + self.browse.width() + M.space_md)
        return hint

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt API
        super().resizeEvent(event)
        self._fit_directory()

    def eventFilter(self, watched, event) -> bool:  # noqa: N802 - Qt API
        if watched is self.directory and event.type() in (QEvent.Type.FocusIn, QEvent.Type.FocusOut):
            self.directory.setClearButtonEnabled(event.type() == QEvent.Type.FocusIn)
            self._fit_directory()
        return super().eventFilter(watched, event)
