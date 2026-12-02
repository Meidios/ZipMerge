"""A shared cursor light clipped to the faces of adjacent controls."""

from PySide6.QtCore import QEvent, QObject, QPointF, Property, QPropertyAnimation, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPalette, QRadialGradient
from PySide6.QtWidgets import QApplication, QComboBox, QLineEdit, QPushButton, QTabBar, QToolButton, QWidget

from .motion import animations_enabled, refresh_animation_preference
from .tokens import COMFORTABLE as M


def _eligible(widget):
    if isinstance(widget, QToolButton):
        return (widget.objectName() != "titleSettings" and widget.property("role") != "captionHistory"
                and not isinstance(widget.parentWidget(), (QTabBar, QLineEdit)))
    return isinstance(widget, (QPushButton, QComboBox))


class _Light(QWidget):
    def __init__(self, control):
        super().__init__(control)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.center = QPointF()
        self._strength = 0.0
        self.lit = False
        self.animation = QPropertyAnimation(self, b"strength", self)
        self.animation.setDuration(M.duration_pointer_light)
        self.animation.finished.connect(self._finish)
        self.lower()  # Child labels and editable combo fields stay above the light.

    def _set_strength(self, value):
        self._strength = value
        self.update()

    strength = Property(float, lambda self: self._strength, _set_strength)

    def follow(self, center):
        self.center = center
        if not self.isVisible():
            self.setGeometry(self.parentWidget().rect())
            self.show()
        self.fade(True)
        self.update()

    def fade(self, lit):
        if self.lit != lit:
            self.lit = lit
            self.animation.stop()
            self.animation.setStartValue(self._strength)
            self.animation.setEndValue(float(lit))
            self.animation.start()

    def reset(self):
        self.animation.stop()
        self.lit = False
        self._strength = 0.0
        self.hide()

    def _finish(self):
        if not self.lit:
            self.hide()

    def paintEvent(self, event):  # noqa: N802
        face = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        ink = self.window().palette().color(QPalette.ColorRole.WindowText)
        ink.setAlpha(round(M.pointer_light_alpha * self._strength))
        transparent = QColor(ink)
        transparent.setAlpha(0)
        light = QRadialGradient(self.center, M.pointer_light_radius)
        light.setColorAt(0, ink)
        light.setColorAt(1, transparent)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(light)
        painter.drawRoundedRect(face, M.radius_control - 1, M.radius_control - 1)
        painter.end()


class PointerLights(QObject):
    """Observe hover on the Qt parent that lays out a group, including its gaps."""

    def __init__(self, app):
        super().__init__(app)
        self.active = {}
        # PySide ties the accessibility wrapper's lifetime to the style hints wrapper.
        self._style_hints = app.styleHints()
        self.accessibility = self._style_hints.accessibility()
        self.accessibility.contrastPreferenceChanged.connect(self.clear)
        app.applicationStateChanged.connect(self._system_changed)

    @classmethod
    def install(cls, app):
        if isinstance(app, QApplication) and app.findChild(cls, options=Qt.FindChildOption.FindDirectChildrenOnly) is None:
            service = cls(app)
            app.installEventFilter(service)
            for widget in app.allWidgets():
                if _eligible(widget) and widget.isVisible():
                    service._watch_group(widget)

    @staticmethod
    def _watch_group(control):
        group = control.parentWidget()
        if group is not None and not group.property("pointerLightGroup"):
            group.setProperty("pointerLightGroup", True)
            group.setAttribute(Qt.WidgetAttribute.WA_Hover)

    def _system_changed(self, *_args):
        refresh_animation_preference()
        self.clear()

    def clear(self, *_args):
        for light in tuple(self.active.values()):
            light.reset()

    def _move(self, group, position):
        if (not animations_enabled() or self.accessibility.contrastPreference() == Qt.ContrastPreference.HighContrast
                or QApplication.mouseButtons() or QApplication.activePopupWidget()):
            self.clear()
            return
        modal = QApplication.activeModalWidget()
        if not group.window().isActiveWindow() or (modal is not None and group.window() is not modal):
            return
        radius = M.pointer_light_radius
        for control in group.children():
            if not _eligible(control) or not control.isVisible() or not control.isEnabled():
                continue
            center = position - QPointF(control.pos())
            light = self.active.get(control)
            if QRectF(control.rect()).adjusted(-radius, -radius, radius, radius).contains(center):
                if light is None:
                    light = control.findChild(_Light, options=Qt.FindChildOption.FindDirectChildrenOnly)
                    if light is None:
                        light = _Light(control)
                    self.active[control] = light
                light.follow(center)
            elif light is not None:
                light.fade(False)

    def eventFilter(self, widget, event):
        kind = event.type()
        if kind == QEvent.Type.Show:
            if _eligible(widget):
                self._watch_group(widget)
            elif isinstance(widget, QWidget) and widget.isWindow() and (widget.isModal() or widget.windowType() == Qt.WindowType.Popup):
                self.clear()
        elif kind in (QEvent.Type.HoverEnter, QEvent.Type.HoverMove) and widget.property("pointerLightGroup"):
            self._move(widget, event.position())
        elif kind == QEvent.Type.ThemeChange and isinstance(widget, QWidget) and widget.isWindow():
            self._system_changed()
        elif self.active:
            if kind == QEvent.Type.HoverLeave and widget.property("pointerLightGroup"):
                for control, light in tuple(self.active.items()):
                    if control.parentWidget() is widget:
                        light.fade(False)
            elif kind in (QEvent.Type.Hide, QEvent.Type.Destroy):
                if isinstance(widget, _Light):
                    self.active.pop(widget.parentWidget(), None)
                    if kind == QEvent.Type.Hide and not widget.isHidden():
                        widget.reset()
                elif widget in self.active:
                    self.active[widget].reset()
            elif kind == QEvent.Type.EnabledChange and widget in self.active and not widget.isEnabled():
                self.active[widget].reset()
            elif kind == QEvent.Type.Resize and widget in self.active:
                self.active[widget].setGeometry(widget.rect())
            elif kind in (QEvent.Type.WindowDeactivate, QEvent.Type.MouseButtonPress, QEvent.Type.NonClientAreaMouseButtonPress,
                          QEvent.Type.KeyPress, QEvent.Type.Wheel, QEvent.Type.DragEnter):
                self.clear()
        return False
