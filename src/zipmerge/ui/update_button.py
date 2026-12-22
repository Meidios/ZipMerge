"""Title-bar action for the shared update task."""

from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath
from PySide6.QtWidgets import QToolButton

from ..i18n import tr
from .design.icons import qcolor


class UpdateButton(QToolButton):
    def __init__(self, checker, theme):
        super().__init__()
        self.checker = checker
        self.theme = theme
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.clicked.connect(checker.activate)
        checker.state_changed.connect(self.refresh)
        self.refresh()

    def refresh(self):
        label = self.checker.action_label()
        self.setText(label)
        self.setAccessibleName(label)
        self.setToolTip(self.checker.status)
        self.setEnabled(not self.checker.busy)
        self.setVisible(bool(label))
        self.update()

    def sizeHint(self):  # noqa: N802
        m = self.theme.metrics()
        fm = self.fontMetrics()
        width = fm.horizontalAdvance(self.text())
        if self.checker.downloading:
            width = max(width, fm.horizontalAdvance(tr("下载中 {0}%", 100)))
        return QSize(width + m.space_xl, max(fm.height() + m.space_xs, m.caption_height - m.space_sm))

    def paintEvent(self, event):  # noqa: N802
        colors = self.theme.palette()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        bounds = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        radius = bounds.height() / 2
        path.addRoundedRect(bounds, radius, radius)
        fill = colors.pressed if self.isDown() else colors.hover if self.underMouse() else colors.card
        painter.fillPath(path, QColor(fill))
        if self.checker.downloading:
            painter.save()
            painter.setClipRect(QRectF(0, 0, self.width() * self.checker.progress / 100, self.height()))
            painter.fillPath(path, qcolor(colors.selection))
            painter.restore()
        focus = self.hasFocus() and self.property("keyboardFocus")
        painter.setPen(QColor(colors.text_primary if focus else colors.border_strong))
        painter.drawPath(path)
        painter.setPen(QColor(colors.text_primary if self.checker.busy else colors.accent_text))
        painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.text())
