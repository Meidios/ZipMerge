"""Show in-control focus cues when navigating with the keyboard."""

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import (
    QAbstractButton, QAbstractSpinBox, QApplication, QComboBox, QLineEdit,
    QListWidget, QTreeView, QPlainTextEdit, QSlider, QTabBar, QTextEdit,
)


_CONTROLS = (QAbstractButton, QAbstractSpinBox, QComboBox, QLineEdit,
             QListWidget, QTreeView, QPlainTextEdit, QSlider, QTabBar, QTextEdit)


def _show_cue(widget, visible):
    if not isinstance(widget, _CONTROLS) or bool(widget.property("keyboardFocus")) == visible:
        return
    widget.setProperty("keyboardFocus", visible)
    style = widget.style()
    style.unpolish(widget)
    style.polish(widget)
    widget.update()
    if isinstance(widget, QListWidget):
        widget.viewport().update()


class KeyboardFocusCues(QObject):
    def __init__(self, app):
        super().__init__(app)
        self.keyboard = False

    @classmethod
    def install(cls, app):
        if isinstance(app, QApplication) and app.findChild(cls, options=Qt.FindChildOption.FindDirectChildrenOnly) is None:
            app.installEventFilter(cls(app))

    def eventFilter(self, receiver, event):
        kind = event.type()
        if kind == QEvent.Type.FocusIn and isinstance(receiver, _CONTROLS):
            reason = event.reason()
            if reason in (Qt.FocusReason.TabFocusReason, Qt.FocusReason.BacktabFocusReason,
                          Qt.FocusReason.ShortcutFocusReason):
                self.keyboard = True
            elif reason == Qt.FocusReason.MouseFocusReason:
                self.keyboard = False
            _show_cue(receiver, self.keyboard)
        elif kind in (QEvent.Type.KeyPress, QEvent.Type.Shortcut) and not self.keyboard:
            self.keyboard = True
            _show_cue(QApplication.focusWidget(), True)
        elif self.keyboard and kind in (QEvent.Type.MouseButtonPress, QEvent.Type.NonClientAreaMouseButtonPress,
                                        QEvent.Type.TouchBegin):
            self.keyboard = False
            _show_cue(QApplication.focusWidget(), False)
        return False
