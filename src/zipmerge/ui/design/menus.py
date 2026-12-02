"""FrameNote title menus using Qt's native action layout and input handling."""

from __future__ import annotations

from PySide6.QtCore import QRect, QSize, Qt
from PySide6.QtGui import QColor, QGuiApplication, QPainter
from PySide6.QtWidgets import QGraphicsDropShadowEffect, QMenu, QMenuBar, QProxyStyle, QStyle, QStyleOptionMenuItem

from .fonts import draw_ui_label
from .icons import icons
from .tokens import COMFORTABLE as M


class _CaptionMenuStyle(QProxyStyle):
    def __init__(self, theme, owner):
        super().__init__()
        self.setParent(owner)
        self.theme = theme

    def polish(self, target):
        result = super().polish(target)
        # Qt's Windows 11 style installs an offset shadow inside the popup
        # window. It would fill the otherwise transparent lower-right corner.
        if isinstance(target, _CaptionPopup) and isinstance(target.graphicsEffect(), QGraphicsDropShadowEffect):
            target.setGraphicsEffect(None)
        return result

    def sizeFromContents(self, kind, option, size, widget=None):
        if kind == QStyle.ContentsType.CT_MenuBarItem:
            padding = M.menu_face_left + M.menu_face_right + 2 * M.menu_header_padding
            return QSize(max(M.menu_header_width, size.width() + padding),
                         max(M.menu_header_height, size.height()))
        if (kind == QStyle.ContentsType.CT_MenuItem
                and option.menuItemType != QStyleOptionMenuItem.MenuItemType.Separator):
            width = size.width() + M.space_xs + M.menu_mark_width + M.space_md
            if "\t" in option.text:
                width += M.space_sm  # QMenu also reserves the widest shortcut in this column.
            if option.menuItemType == QStyleOptionMenuItem.MenuItemType.SubMenu:
                width += M.space_sm + M.space_md
            return QSize(width, max(M.menu_row_height, size.height() + M.space_xs))
        return super().sizeFromContents(kind, option, size, widget)

    def drawControl(self, element, option, painter, widget=None):
        header = element == QStyle.ControlElement.CE_MenuBarItem
        row = (element == QStyle.ControlElement.CE_MenuItem
               and option.menuItemType != QStyleOptionMenuItem.MenuItemType.Separator)
        if not (header or row):
            return super().drawControl(element, option, painter, widget)

        painter.save()
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setFont(widget.font() if header else option.font)
            colors = self.theme.palette()
            flags = Qt.AlignmentFlag.AlignVCenter | Qt.TextFlag.TextSingleLine | Qt.TextFlag.TextShowMnemonic
            if not self.styleHint(QStyle.StyleHint.SH_UnderlineShortcut, option, widget):
                flags |= Qt.TextFlag.TextHideMnemonic
            if header:
                self._draw_header(painter, widget, option, flags, colors)
            else:
                self._draw_row(painter, option, flags, colors)
        finally:
            painter.restore()

    @staticmethod
    def _draw_header(painter, bar, option, flags, colors):
        face = option.rect.adjusted(M.menu_face_left, 0, -M.menu_face_right, 0)
        action = bar.actionAt(option.rect.center())
        face.translate(bar.label_offset(action), 0)
        ink, surface = colors.text_secondary, colors.chrome
        if option.state & QStyle.StateFlag.State_Selected:
            ink, surface = colors.text_primary, colors.hover
            painter.setBrush(QColor(surface))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRoundedRect(face, M.radius_small, M.radius_small)
        if not option.state & QStyle.StateFlag.State_Enabled:
            ink = colors.text_disabled
        draw_ui_label(painter, face.adjusted(M.menu_header_padding, 0, 0, 0), option.text, flags, ink, surface)

    def _draw_row(self, painter, option, flags, colors):
        surface = colors.card
        if option.state & QStyle.StateFlag.State_Selected:
            surface = colors.selection_on_card
            painter.setBrush(QColor(surface))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRoundedRect(option.rect, M.radius_small, M.radius_small)
        enabled = option.state & QStyle.StateFlag.State_Enabled
        ink = colors.text_primary if enabled else colors.text_disabled
        muted = colors.text_secondary if enabled else colors.text_disabled
        content = option.rect.adjusted(M.space_xs, 0, -M.space_md, 0)
        if option.checked:
            self._draw_icon(painter, "checkmark", content.left(), content, M.icon_sm, ink)
        if option.menuItemType == QStyleOptionMenuItem.MenuItemType.SubMenu:
            self._draw_icon(painter, "chevron_right", content.right() + 1 - M.space_md,
                            content, M.space_md, muted)
            content.adjust(0, 0, -M.space_md - M.space_sm, 0)
        label, _, shortcut = option.text.partition("\t")
        if shortcut:
            alignment = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
            draw_ui_label(painter, content, shortcut, alignment, muted, surface)
            content.adjust(0, 0, -option.reservedShortcutWidth - M.space_sm, 0)
        draw_ui_label(painter, content.adjusted(M.menu_mark_width, 0, 0, 0), label, flags, ink, surface)

    @staticmethod
    def _draw_icon(painter, name, x, row, size, color):
        pixmap = icons().pixmap(name, size, color, ratio=painter.device().devicePixelRatioF())
        if pixmap is not None:
            painter.drawPixmap(x, row.y() + (row.height() - size) // 2, pixmap)


class _CaptionPopup(QMenu):
    def showEvent(self, event):
        bar = self.parentWidget()
        if isinstance(bar, CaptionMenuBar):
            action = self.menuAction()
            bounds = bar.actionGeometry(action)
            trigger = QRect(bar.mapToGlobal(bounds.topLeft()), bounds.size())
            screen = QGuiApplication.screenAt(trigger.center()) or QGuiApplication.primaryScreen()
            # Keep Qt's vertical flip and sideways placement when screen space is limited.
            if screen and (self.y() > trigger.bottom() or self.geometry().bottom() < trigger.top()):
                area = screen.availableGeometry()
                x = trigger.left() + bar.label_offset(action) + M.space_md
                self.move(max(area.left(), min(x, area.right() + 1 - self.width())), self.y())
        super().showEvent(event)


class CaptionMenuBar(QMenuBar):
    def __init__(self, theme, parent):
        super().__init__(parent)
        self.setNativeMenuBar(False)
        self.setObjectName("captionMenu")
        self._menu_style = _CaptionMenuStyle(theme, self)
        self.setStyle(self._menu_style)

    def label_offset(self, action):
        actions = self.actions()
        return M.space_xs if actions and action == actions[0] else 0

    def add_popup(self, title, parent=None):
        parent = parent or self
        menu = _CaptionPopup(title, parent)
        menu.setObjectName("captionPopup")
        menu.setStyle(self._menu_style)
        menu.setMinimumWidth(M.menu_row_width + 2 * (M.space_xs + 1))
        # The constructor keeps the popup parented to its owner. Register the
        # existing action without reparenting the popup or resetting its flags.
        parent.addAction(menu.menuAction())
        menu.setWindowFlags(menu.windowFlags() | Qt.WindowType.FramelessWindowHint | Qt.WindowType.NoDropShadowWindowHint)
        menu.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        return menu
