"""Help, project information and readable release notes for the desktop app."""

from __future__ import annotations

import re

from PySide6.QtCore import QEvent, QSize, Qt
from PySide6.QtGui import QTextBlockFormat, QTextCursor
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QLabel,
    QScrollArea, QVBoxLayout, QWidget,
)

from .. import __version__
from ..core.updates import VERSION, localized_notes
from ..i18n import tr
from ..util.paths import app_root
from .design.tokens import COMFORTABLE as M
from .design.widgets import ParagraphLabel, WrappingRow, available_screen_size
from .language import current_language
from .markdown_view import MarkdownView


def _label(text, variant=None):
    if variant in (None, "secondary"):
        return ParagraphLabel(text, variant=variant or "body")
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    if variant:
        label.setProperty("variant", variant)
    return label


class InfoDialog(QDialog):
    def __init__(self, parent, title, width=580):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle(title)
        self.setWindowFlag(Qt.WindowType.WindowContextHelpButtonHint, False)
        self.setMinimumWidth(min(width, 420))
        self.resize(width, self.height())
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(M.space_xl, M.space_xl, M.space_xl, M.space_lg)
        self.body.setSpacing(M.space_md)
        self.buttons = QDialogButtonBox(self)

    def finish(self):
        close = self.buttons.addButton(tr("关闭"), QDialogButtonBox.ButtonRole.RejectRole)
        close.clicked.connect(self.reject)
        close.setDefault(True)
        self.body.addWidget(self.buttons)


class AboutDialog(InfoDialog):
    def __init__(self, parent):
        from .settings_info import AboutPage
        super().__init__(parent, tr("关于 ZipMerge"), 500)
        self.body.addWidget(AboutPage())
        self.finish()
        self.resize(500, self.sizeHint().height())


class HelpDialog(InfoDialog):
    def __init__(self, parent):
        from .settings_info import GuidePage
        from .shortcuts import defaults, load_bindings
        super().__init__(parent, tr("使用说明"))
        settings = getattr(parent, "settings", None)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(GuidePage(load_bindings(settings) if settings is not None else defaults()))
        self.body.addWidget(scroll, 1)
        self.finish()
        self.resize(QSize(580, 540).boundedTo(available_screen_size(self)))


class NotesView(MarkdownView):
    def _set_leading(self):
        block = self.document().begin()
        cursor = QTextCursor(self.document())
        fmt = QTextBlockFormat()
        fmt.setLineHeight(round(self.fontInfo().pixelSize() * M.prose_line_height / M.font_body),
                          QTextBlockFormat.LineHeightTypes.MinimumHeight.value)
        cursor.beginEditBlock()
        while block.isValid():
            if not block.blockFormat().headingLevel():
                cursor.setPosition(block.position())
                cursor.mergeBlockFormat(fmt)
            block = block.next()
        cursor.endEditBlock()

    def changeEvent(self, event):  # noqa: N802
        super().changeEvent(event)
        if event.type() == QEvent.Type.FontChange and self.document() is not None:
            self._set_leading()

    def show_notes(self, notes: str):
        text = localized_notes(notes, current_language())
        if text:
            self.show_markdown(text)
        else:
            self.setPlainText(tr("此版本没有提供更新说明。"))
        self._set_leading()
        self.verticalScrollBar().setValue(0)


class ReleaseHistory(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.versions = QComboBox()
        layout.addLayout(WrappingRow.widgets(_label(tr("查看版本")), self.versions))
        self.notes = NotesView()
        self.versions.setAccessibleName(tr("查看版本"))
        self.notes.setAccessibleName(tr("更新记录"))
        layout.addWidget(self.notes, 1)
        folder = app_root() / "docs" / "releases"
        versions = {p.stem[1:] for p in folder.glob("v*.md") if re.fullmatch("v" + VERSION, p.stem)}
        if __version__ in versions or not versions:
            self.versions.addItem(tr("当前版本 {0}", __version__), __version__)
        for version in sorted(versions - {__version__}, key=lambda v: tuple(map(int, v.split("."))), reverse=True):
            self.versions.addItem(version, version)

        def show_version():
            try:
                text = (folder / f"v{self.versions.currentData()}.md").read_text(encoding="utf-8")
            except (OSError, UnicodeError):
                text = ""
            self.notes.show_notes(text)
        self.versions.currentIndexChanged.connect(show_version)
        show_version()


class HistoryDialog(InfoDialog):
    def __init__(self, parent, previous=None):
        super().__init__(parent, tr("更新记录"), 620)
        self.resize(620, 440)
        self.body.addWidget(_label(tr("已更新至 ZipMerge {0}", __version__) if previous else
                                   tr("ZipMerge {0}", __version__), "historyTitle"))
        if previous:
            self.body.addWidget(_label(tr("上次版本：{0}", previous), "secondary"))
        history = ReleaseHistory()
        self.versions, self.notes = history.versions, history.notes
        self.body.addWidget(history, 1)
        self.finish()


class UpdateOffer(InfoDialog):
    def __init__(self, parent, release, current):
        super().__init__(parent, tr("发现新版本"), 620)
        self.resize(620, 430)
        self.body.addWidget(_label(tr("ZipMerge {0} 已发布，当前版本为 {1}。", release.version, current), "subtitle"))
        self.body.addWidget(_label(tr("本次更新")))
        self.notes = NotesView()
        self.notes.show_notes(release.notes)
        self.body.addWidget(self.notes, 1)
        self.body.addWidget(_label(tr("更新将下载安装包，校验后打开安装向导。安装前请先导出需要保留的会话内容。")
                                   if release.installer else tr("此版本没有可校验的安装包，可以前往发布页面查看。"), "secondary"))
        self.choice = "later"
        for key, label in (("update", tr("下载并更新")), ("skip", tr("跳过此版本")),
                           ("page", tr("打开 GitHub Release")), ("later", tr("稍后"))):
            button = self.buttons.addButton(label, QDialogButtonBox.ButtonRole.ActionRole)
            button.clicked.connect(lambda checked=False, k=key: self._choose(k))
            if key == "update":
                button.setProperty("variant", "primary")
                button.setEnabled(release.installer is not None)
            button.setAutoDefault(False)
            if key == "later":
                button.setDefault(True)
        self.body.addWidget(self.buttons)

    def _choose(self, key):
        self.choice = key
        self.accept()
