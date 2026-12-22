"""Presentation components shared by the archive workspace."""

from html import escape

from PySide6.QtCore import QEvent, QSize, Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QBoxLayout, QCheckBox, QHBoxLayout, QLabel, QProgressBar, QSizePolicy, QVBoxLayout, QWidget

from .icons import glyph
from .fonts import tabular_font
from .tokens import COMFORTABLE as M


def available_screen_size(window):
    """Use an application-owned screen when sizing short-lived dialogs."""
    owner = window.parentWidget() or window
    center = owner.window().frameGeometry().center()
    screen = QGuiApplication.screenAt(center) or QGuiApplication.primaryScreen()
    return screen.availableGeometry().size()


class ParagraphLabel(QLabel):
    """Wrap literal explanatory text at the theme's scaled paragraph leading."""

    def __init__(self, text: str = "", *, variant: str = "secondary"):
        super().__init__()
        self._plain = text
        self.setProperty("variant", variant)
        self.setTextFormat(Qt.TextFormat.RichText)
        self.setWordWrap(True)
        self.setText(text)

    def text(self) -> str:
        return self._plain

    def setText(self, text: str) -> None:  # noqa: N802
        self._plain = text
        self.setAccessibleName(text)
        self._format_paragraph()

    def changeEvent(self, event):  # noqa: N802
        super().changeEvent(event)
        if event.type() == QEvent.Type.FontChange and hasattr(self, "_plain"):
            self._format_paragraph()

    def _format_paragraph(self):
        note = self.property("variant") == "secondary"
        height = M.note_line_height / M.font_note if note else M.prose_line_height / M.font_body
        leading = round(self.fontInfo().pixelSize() * height)
        content = escape(self._plain).replace("\n", "<br>")
        rich = f'<p style="margin:0; line-height:{leading}px">{content}</p>'
        if super().text() != rich:
            super().setText(rich)


class WrappingCheckBox(QCheckBox):
    """Keep the native indicator and keyboard behavior for multi-line labels."""

    def __init__(self, text):
        super().__init__()
        self.setAccessibleName(text)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        self._label = QLabel(text)
        self._label.setWordWrap(True)
        self._label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        row = QHBoxLayout(self)
        row.setContentsMargins(M.icon_sm + M.space_inline, 0, 0, 0)
        row.addWidget(self._label)

    def sizeHint(self):  # noqa: N802
        return self.layout().sizeHint()

    def minimumSizeHint(self):  # noqa: N802
        return self.layout().minimumSize()

    def hitButton(self, pos):  # noqa: N802
        return self.rect().contains(pos)


class WrappingRow(QBoxLayout):
    """Report the required height before the enclosing grid places either row."""

    def __init__(self, first, second, *, stretch_first: bool, wrap_at_hint=False):
        super().__init__(QBoxLayout.Direction.LeftToRight)
        self.setContentsMargins(0, 0, 0, 0)
        self.setSpacing(M.space_sm)
        self._first, self._second = first, second
        self._wrap_at_hint = wrap_at_hint
        self.addLayout(first, int(stretch_first))
        self.addLayout(second, int(not stretch_first))

    @classmethod
    def widgets(cls, first, second, *, stretch_first=True):
        left, right = QHBoxLayout(), QHBoxLayout()
        left.addWidget(first)
        right.addWidget(second)
        return cls(left, right, stretch_first=stretch_first, wrap_at_hint=True)

    def minimumSize(self):  # noqa: N802
        return self._first.minimumSize().expandedTo(self._second.minimumSize())

    def sizeHint(self):  # noqa: N802
        # A parent row must see the full width even after its child has wrapped.
        first, second = self._first.sizeHint(), self._second.sizeHint()
        return QSize(first.width() + self.spacing() + second.width(), max(first.height(), second.height()))

    def _wraps(self, width):
        if self._wrap_at_hint:
            return width < self._first.sizeHint().width() + self.spacing() + self._second.sizeHint().width()
        return width < self._first.minimumSize().width() + self.spacing() + self._second.minimumSize().width()

    def hasHeightForWidth(self):  # noqa: N802
        return True

    def heightForWidth(self, width):  # noqa: N802
        first, second = self._first.sizeHint().height(), self._second.sizeHint().height()
        if self._wraps(width):
            if self._wrap_at_hint:
                first = max(first, self._first.heightForWidth(width))
                second = max(second, self._second.heightForWidth(width))
            return first + self.spacing() + second
        return max(first, second)

    def setGeometry(self, rect):  # noqa: N802
        direction = QBoxLayout.Direction
        self.setDirection(direction.TopToBottom if self._wraps(rect.width()) else direction.LeftToRight)
        super().setGeometry(rect)


class EmptyState(QWidget):
    """Centered guidance that leaves the underlying view available for drops."""

    def __init__(self, icon_name: str, text: str):
        super().__init__()
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        mark = QLabel(glyph(icon_name, M.space_xl))
        mark.setProperty("role", "emptyIcon")
        mark.setFixedSize(M.space_xl * 2, M.space_xl * 2)
        mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hint = QLabel(text)
        hint.setProperty("role", "empty")
        hint.setWordWrap(True)
        hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(M.space_md, M.space_sm, M.space_md, M.space_sm)
        layout.setSpacing(M.space_md)
        layout.addStretch()
        layout.addWidget(mark, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addWidget(hint)
        layout.addStretch()


class TaskProgress(QWidget):
    """Keep the numeric readout legible beside a thin, read-only progress bar."""

    def __init__(self):
        super().__init__()
        self.bar = QProgressBar()
        self.bar.setObjectName("taskProgress")
        self.bar.setFixedHeight(M.space_sm)
        self.bar.setTextVisible(False)
        self.percent = QLabel()
        self.percent.setFont(tabular_font(self.percent.font()))
        self.percent.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(M.space_sm)
        layout.addWidget(self.bar, 1)
        layout.addWidget(self.percent)
        self.bar.valueChanged.connect(self.update_readout)

    def set_busy(self, busy: bool) -> None:
        self.bar.setRange(0, 0 if busy else 100)
        self.update_readout()

    def update_readout(self) -> None:
        self.percent.setText(self.bar.text())
