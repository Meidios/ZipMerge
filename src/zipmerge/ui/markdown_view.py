"""Read-only Markdown rendering shared by file previews and release notes."""

from PySide6.QtCore import QByteArray
from PySide6.QtGui import QTextDocument
from PySide6.QtWidgets import QTextBrowser


class MarkdownView(QTextBrowser):
    def __init__(self):
        super().__init__()
        self.setOpenLinks(False)
        self.setOpenExternalLinks(False)

    def loadResource(self, resource_type, url):
        return QByteArray()

    def show_markdown(self, text: str) -> None:
        flags = QTextDocument.MarkdownFeature
        self.document().setMarkdown(text.removeprefix("\ufeff"), flags.MarkdownDialectGitHub | flags.MarkdownNoHTML)
        self.verticalScrollBar().setValue(0)
        self.horizontalScrollBar().setValue(0)
