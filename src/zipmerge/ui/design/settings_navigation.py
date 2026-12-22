"""FrameNote settings navigation, with Qt retaining selection and scrolling."""

from PySide6.QtCore import QItemSelectionModel, QRect, QSize, Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QLabel, QListWidget, QStyle, QStyledItemDelegate, QStyleOptionViewItem

from .fonts import draw_ui_label


_LABEL_FLAGS = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter | Qt.TextFlag.TextSingleLine


class SettingsTitle(QLabel):
    def __init__(self, text, theme):
        super().__init__(text)
        self.theme = theme
        self.setProperty("variant", "settingsTitle")

    def paintEvent(self, event):
        colors = self.theme.palette()
        with QPainter(self) as painter:
            draw_ui_label(painter, self.contentsRect(), self.text(), _LABEL_FLAGS, colors.text_primary, colors.chrome)


class _NavigationDelegate(QStyledItemDelegate):
    def sizeHint(self, option, index):
        m = self.parent().theme.metrics()
        width = 2 * m.nav_tile_padding_x + m.nav_icon + m.space_inline + option.fontMetrics.horizontalAdvance(index.data())
        height = max(m.nav_icon, option.fontMetrics.height()) + 2 * (m.nav_tile_padding_y + m.nav_tile_margin)
        return QSize(width, height)

    def paint(self, painter, option, index):
        view = self.parent()
        m = view.theme.metrics()
        colors = view.theme.palette()
        item = QStyleOptionViewItem(option)
        self.initStyleOption(item, index)
        face = item.rect.adjusted(0, m.nav_tile_margin, 0, -m.nav_tile_margin)
        surface = colors.card
        keyboard = False
        if item.state & QStyle.StateFlag.State_Selected:
            keyboard = view.hasFocus() and view.property("keyboardFocus")
            surface = colors.selection_solid if colors.mode == "light" else colors.divider
        elif item.state & QStyle.StateFlag.State_MouseOver:
            surface = colors.hover

        painter.save()
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            if surface != colors.card:
                painter.setPen(QColor(colors.text_primary) if keyboard else Qt.PenStyle.NoPen)
                painter.setBrush(QColor(surface))
                painter.drawRoundedRect(face, m.radius_control, m.radius_control)
            content = face.adjusted(m.nav_tile_padding_x, 0, -m.nav_tile_padding_x, 0)
            icon_y = content.y() + (content.height() - m.nav_icon) // 2
            item.icon.paint(painter, QRect(content.x(), icon_y, m.nav_icon, m.nav_icon))
            content.adjust(m.nav_icon + m.space_inline, 0, 0, 0)
            text = item.fontMetrics.elidedText(item.text, item.textElideMode, max(0, content.width()))
            painter.setFont(item.font)
            draw_ui_label(painter, content, text, _LABEL_FLAGS, colors.text_primary, surface)
        finally:
            painter.restore()


class SettingsNavigation(QListWidget):
    def __init__(self, theme):
        super().__init__()
        self.theme = theme
        self.setObjectName("settingsNavigation")
        self.setItemDelegate(_NavigationDelegate(self))
        side = theme.metrics().nav_icon
        self.setIconSize(QSize(side, side))
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setMouseTracking(True)

    def selectionCommand(self, index, event=None):
        # A visible page always has a selected entry, including after Ctrl+click.
        if index.isValid():
            return QItemSelectionModel.SelectionFlag.ClearAndSelect
        return QItemSelectionModel.SelectionFlag.NoUpdate
