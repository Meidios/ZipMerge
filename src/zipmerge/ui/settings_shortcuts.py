"""Searchable shortcut groups and an in-window binding editor."""

from PySide6.QtCore import QEvent, QSize, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton, QScrollArea,
    QSizePolicy, QVBoxLayout, QWidget,
)

from ..i18n import tr
from .design.tokens import COMFORTABLE as M
from .design.widgets import ParagraphLabel, WrappingRow
from .settings_info import card, heading, page_layout
from .shortcuts import commands, defaults, display_keys, key_binding, mouse_binding, valid_binding


class CaptureField(QLineEdit):
    captured = Signal(str)
    cancelled = Signal()

    def __init__(self):
        super().__init__()
        self.recording = False

    def set_recording(self, enabled):
        self.recording = enabled
        self.setReadOnly(enabled)

    def event(self, event):
        if self.recording and event.type() == QEvent.Type.ShortcutOverride:
            event.accept()
            return True
        if self.recording and event.type() == QEvent.Type.KeyPress:
            if event.key() == Qt.Key.Key_Escape:
                self.cancelled.emit()
            elif event.key() in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab):
                return super().event(event)
            elif not event.isAutoRepeat():
                key = key_binding(event)
                if key:
                    self.captured.emit(key)
            return True
        if self.recording and event.type() == QEvent.Type.MouseButtonPress:
            key = mouse_binding(event)
            if key and key not in ("MouseLeft", "MouseRight"):
                self.captured.emit(key)
                return True
        return super().event(event)


class BindingEditor(QFrame):
    def __init__(self, page, cmd):
        self.page = page
        self.owner = page.window()
        super().__init__(self.owner)
        self.cmd = cmd
        self.keys = list(page.bindings[cmd.id])
        self.selected = None
        self.setObjectName("shortcutOverlay")
        self.owner.installEventFilter(self)
        self.setGeometry(self.owner.rect())
        self.background = [w for w in self.owner.findChildren(QWidget, options=Qt.FindChildOption.FindDirectChildrenOnly)
                           if w is not self and w.isVisible() and w.isEnabled()]
        for widget in self.background:
            widget.setEnabled(False)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(M.space_lg, M.space_md, M.space_lg, M.space_md)
        layout.addStretch()
        box = QFrame()
        box.setProperty("role", "editorCard")
        box.setMaximumWidth(540)
        box.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        center = QHBoxLayout()
        center.addStretch(1)
        center.addWidget(box, 10)
        center.addStretch(1)
        layout.addLayout(center)
        layout.addStretch()
        body = QVBoxLayout(box)
        body.setContentsMargins(M.space_lg, M.space_md, M.space_lg, M.space_md)
        body.addWidget(heading(tr("编辑快捷键 · {0}", cmd.name.rstrip("…"))))
        body.addWidget(ParagraphLabel(tr("在录入框中按下组合键，或按住修饰键并点击鼠标。可为同一操作保留多个键位。")))
        self.field = CaptureField()
        self.field.set_recording(True)
        self.field.setAccessibleName(tr("录入快捷键"))
        self.field.setPlaceholderText(tr("按下新的快捷键"))
        self.field.captured.connect(self.capture)
        self.field.cancelled.connect(self.dismiss)
        body.addWidget(self.field)
        existing = QHBoxLayout()
        self.picker = QComboBox()
        self.picker.setAccessibleName(tr("当前绑定"))
        self.picker.setPlaceholderText(tr("未设置"))
        self.picker.activated.connect(self.select_key)
        existing.addWidget(QLabel(tr("当前绑定")))
        existing.addWidget(self.picker, 1)
        body.addLayout(existing)
        self.message = ParagraphLabel()
        body.addWidget(self.message)
        self.add = QPushButton(tr("添加键位"))
        self.add.clicked.connect(self.append_key)
        self.remove = QPushButton(tr("移除键位"))
        self.remove.clicked.connect(self.remove_key)
        for b in (self.add, self.remove):
            b.setAutoDefault(False)
        body.addLayout(WrappingRow.widgets(self.add, self.remove))
        footer = QHBoxLayout()
        footer.addStretch()
        cancel = QPushButton(tr("取消"))
        cancel.clicked.connect(self.dismiss)
        self.confirm = QPushButton(tr("确定"))
        self.confirm.clicked.connect(self.commit)
        for b in (cancel, self.confirm):
            b.setAutoDefault(False)
            footer.addWidget(b)
        body.addLayout(footer)
        self.selected = 0 if self.keys else None
        self.refresh()
        self.show()
        self.raise_()
        self.field.setFocus()

    def eventFilter(self, widget, event):
        if widget is self.owner and event.type() == QEvent.Type.Resize:
            self.setGeometry(self.owner.rect())
        return False

    def refresh(self):
        self.picker.clear()
        for key in self.keys:
            self.picker.addItem(display_keys((key,)))
        self.picker.setCurrentIndex(self.selected if self.selected is not None else -1)
        self.field.setText(display_keys([self.keys[self.selected]]) if self.selected is not None else "")
        self.remove.setEnabled(self.selected is not None)
        self.confirm.setEnabled(True)
        self.message.hide()

    def select_key(self, index):
        self.selected = index
        self.refresh()
        self.field.setFocus()

    def remove_key(self):
        if self.selected is not None:
            self.keys.pop(self.selected)
            self.selected = 0 if self.keys else None
            self.refresh()
            self.field.setFocus()

    def append_key(self):
        self.selected = None
        self.refresh()
        self.field.setFocus()

    def capture(self, key):
        conflict = self.page.conflict(self.cmd.id, (key,))
        if conflict or not valid_binding(key):
            self.message.setText(tr("此键位已用于「{0}」。", conflict) if conflict else tr("此组合由系统或选择操作使用，请换一个键位。"))
            self.message.show()
            self.confirm.setEnabled(False)
            return
        if key in self.keys:
            self.selected = self.keys.index(key)
        elif self.selected is None:
            self.keys.append(key)
            self.selected = len(self.keys) - 1
        else:
            self.keys[self.selected] = key
        self.refresh()

    def commit(self):
        if self.confirm.isEnabled():
            self.page.bindings[self.cmd.id] = tuple(self.keys)
            self.page.refresh()
            self.page.edited.emit()
            self.dismiss()

    def dismiss(self):
        self.owner.removeEventFilter(self)
        for widget in self.background:
            widget.setEnabled(True)
        self.hide()
        self.page.editor = None
        row = self.page.rows[self.cmd.id]
        (row if row.isVisible() else self.page.search).setFocus(Qt.FocusReason.OtherFocusReason)
        self.deleteLater()


class ShortcutRow(QPushButton):
    def __init__(self, name):
        super().__init__()
        self.setProperty("role", "shortcutRow")
        self.setAutoDefault(False)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        row = QHBoxLayout(self)
        row.setContentsMargins(M.space_sm, M.space_xs, M.space_sm, M.space_xs)
        self.name = QLabel(name)
        self.name.setWordWrap(True)
        self.badge = QLabel()
        self.badge.setWordWrap(True)
        self.badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.badge.setMinimumWidth(86)
        for label in (self.name, self.badge):
            label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        row.addWidget(self.name, 1)
        row.addWidget(self.badge)

    def set_keys(self, keys):
        text = display_keys(keys) or tr("未设置")
        self.badge.setText(text)
        variant = "boundKey" if keys else "emptyKey"
        if self.badge.property("variant") != variant:
            self.badge.setProperty("variant", variant)
            self.badge.style().unpolish(self.badge)
            self.badge.style().polish(self.badge)
        self.setAccessibleName(tr("{0} · {1}", self.name.text(), text))
        self.setToolTip(self.accessibleName())

    def sizeHint(self):  # noqa: N802
        return self.layout().sizeHint() if self.layout() else super().sizeHint()

    def minimumSizeHint(self):  # noqa: N802
        return QSize(0, self.sizeHint().height())


class ShortcutPage(QWidget):
    edited = Signal()

    def __init__(self, bindings):
        super().__init__()
        self.bindings = bindings
        self.catalog = commands()
        self.editor = None
        self.key_filter = ""
        layout = page_layout(self)
        top = QHBoxLayout()
        self.search = CaptureField()
        self.search.setAccessibleName(tr("搜索快捷键"))
        self.search.setClearButtonEnabled(True)
        top.addWidget(self.search, 1)
        self.by_key = QCheckBox(tr("按键查找"))
        top.addWidget(self.by_key)
        layout.addLayout(top)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        content = QWidget()
        content.setProperty("role", "settingsPage")
        groups = QVBoxLayout(content)
        groups.setContentsMargins(0, 0, M.space_xs, 0)
        groups.setSpacing(M.settings_card_gap)
        self.rows = {}
        self.groups = {}
        for group in dict.fromkeys(cmd.group for cmd in self.catalog):
            body = card(groups, None)
            reset = QPushButton(tr("恢复本组默认值"))
            reset.setAutoDefault(False)
            reset.clicked.connect(lambda _, g=group: self.reset(g))
            body.addLayout(WrappingRow.widgets(heading(group), reset))
            self.groups[group] = body.parentWidget()
            for cmd in (c for c in self.catalog if c.group == group):
                button = ShortcutRow(cmd.name.rstrip("…"))
                button.clicked.connect(lambda _, c=cmd: self.open_editor(c))
                self.rows[cmd.id] = button
                body.addWidget(button)
        self.empty = ParagraphLabel(tr("没有匹配的操作"))
        groups.addWidget(self.empty)
        groups.addStretch()
        self.scroll.setWidget(content)
        layout.addWidget(self.scroll, 1)
        self.notice = ParagraphLabel()
        layout.addWidget(self.notice)
        self.notice.hide()
        self.by_key.toggled.connect(self.search_mode)
        self.search.textChanged.connect(self.refresh)
        self.search.captured.connect(self.find_key)
        self.search.cancelled.connect(lambda: self.by_key.setChecked(False))
        self.search_mode(False)

    def search_mode(self, by_key):
        self.key_filter = ""
        self.search.clear()
        self.search.set_recording(by_key)
        self.search.setPlaceholderText(tr("按下要查找的快捷键") if by_key else tr("输入操作名称"))
        self.search.setFocus()
        self.refresh()

    def find_key(self, key):
        self.key_filter = key
        self.search.setText(display_keys((key,)))
        self.refresh()

    def refresh(self, *_args):
        text = self.search.text().strip().casefold()
        visible = set()
        for cmd in self.catalog:
            keys = self.bindings[cmd.id]
            button = self.rows[cmd.id]
            button.set_keys(keys)
            label = button.badge.text()
            match = (not text or self.key_filter in keys) if self.by_key.isChecked() else text in (cmd.name + cmd.group + label).casefold()
            button.setVisible(match)
            if match:
                visible.add(cmd.group)
        for group, box in self.groups.items():
            box.setVisible(group in visible)
        self.empty.setVisible(not visible)

    def open_editor(self, cmd):
        if self.editor is None:
            self.notice.hide()
            self.editor = BindingEditor(self, cmd)

    def conflict(self, identifier, keys, ignore=()):
        for cmd in self.catalog:
            if cmd.id != identifier and cmd.id not in ignore and set(keys).intersection(self.bindings[cmd.id]):
                return cmd.name.rstrip("…")
        return ""

    def reset(self, group=None):
        base = defaults()
        changing = [cmd.id for cmd in self.catalog if group is None or cmd.group == group]
        for identifier in changing:
            other = self.conflict(identifier, base[identifier], changing)
            if other:
                self.notice.setText(tr("默认键位已用于「{0}」。请先修改该绑定，或恢复本页默认值。", other))
                self.notice.show()
                return
        self.notice.hide()
        self.bindings.update({key: base[key] for key in changing})
        self.refresh()
        self.edited.emit()
