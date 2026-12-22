"""Shortcut definitions, portable preferences and workspace mouse bindings."""

from __future__ import annotations

import json
from dataclasses import dataclass

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QContextMenuEvent, QKeySequence
from PySide6.QtWidgets import (
    QAbstractSpinBox, QApplication, QComboBox, QLineEdit, QPlainTextEdit, QTextEdit, QWidget,
)

from ..i18n import tr
from ..util.settings import KEY_SHORTCUTS


@dataclass(frozen=True)
class Command:
    id: str
    name: str
    group: str
    keys: tuple[str, ...]
    scope: str = "window"


def commands():
    """Resolve localized labels and Qt platform defaults after app startup."""
    key = QKeySequence.StandardKey
    sessions, editing, views = tr("会话与导出"), tr("整理文件"), tr("预览与视图")
    def primary(standard):
        return QKeySequence(standard).toString()
    def aliases(standard):
        return tuple(seq.toString() for seq in QKeySequence.keyBindings(standard))
    return (
        Command("add", tr("添加压缩包…"), sessions, (primary(key.Open),)),
        Command("extract", tr("解压所选到…"), sessions, ("Ctrl+Shift+E",)),
        Command("export", tr("导出…"), sessions, ("Ctrl+E",)),
        Command("new_tab", tr("新建标签页"), sessions, (primary(key.AddTab),)),
        Command("close_tab", tr("关闭标签页"), sessions, (primary(key.Close),)),
        Command("settings", tr("设置…"), sessions, ("Ctrl+,",)),
        Command("quit", tr("退出"), sessions, ("Ctrl+Q",)),
        Command("undo", tr("撤销"), editing, (primary(key.Undo),)),
        Command("redo", tr("重做"), editing, tuple(dict.fromkeys((primary(key.Redo), "Ctrl+Y")))),
        Command("cut", tr("剪切"), editing, (primary(key.Cut),)),
        Command("copy", tr("复制"), editing, aliases(key.Copy), "trees"),
        Command("paste", tr("粘贴"), editing, aliases(key.Paste), "target_tree"),
        Command("select_all", tr("选择目录内容／全部"), editing, aliases(key.SelectAll), "trees"),
        Command("new_folder", tr("新建文件夹"), editing, ("Ctrl+Shift+N",)),
        Command("rename", tr("重命名"), editing, ("F2",), "target"),
        Command("batch", tr("批量重命名"), editing, ("Ctrl+F2",), "target"),
        Command("delete", tr("删除"), editing, ("Del",), "target"),
        Command("locate", tr("在源包中定位"), editing, ()),
        Command("toggle_layout", tr("切换布局"), views, ()),
        Command("show_source", tr("源包面板"), views, ()),
        Command("show_preview", tr("预览面板"), views, ()),
        Command("play", tr("播放／暂停"), views, ("Space",), "playback"),
    )


def defaults():
    return {cmd.id: cmd.keys for cmd in commands()}


MOUSE = {
    Qt.MouseButton.LeftButton: "MouseLeft", Qt.MouseButton.RightButton: "MouseRight",
    Qt.MouseButton.MiddleButton: "MouseMiddle", Qt.MouseButton.BackButton: "MouseBack",
    Qt.MouseButton.ForwardButton: "MouseForward",
}
MODIFIERS = Qt.KeyboardModifier
_MODS = ((MODIFIERS.MetaModifier, "Meta"), (MODIFIERS.ControlModifier, "Ctrl"),
         (MODIFIERS.AltModifier, "Alt"), (MODIFIERS.ShiftModifier, "Shift"))
_RESERVED = {"Tab", "Backtab", "Shift+Tab", "Esc", "Alt+F4", "Alt+Space", "Alt+F", "Alt+E", "Alt+V", "Alt+H",
             "MouseLeft", "MouseRight", "Ctrl+MouseLeft", "Shift+MouseLeft", "Ctrl+Shift+MouseLeft"}


def mouse_binding(event):
    button = MOUSE.get(event.button())
    if button:
        return "+".join([name for flag, name in _MODS if event.modifiers() & flag] + [button])
    return ""


def key_binding(event):
    if event.key() in (Qt.Key.Key_unknown, Qt.Key.Key_Control, Qt.Key.Key_Shift, Qt.Key.Key_Alt,
                       Qt.Key.Key_Meta, Qt.Key.Key_AltGr):
        return ""
    return QKeySequence(event.keyCombination()).toString()


def is_mouse(key):
    return key.rsplit("+", 1)[-1] in MOUSE.values()


def valid_binding(key):
    if not isinstance(key, str) or not key or key in _RESERVED:
        return False
    if is_mouse(key):
        mods = key.split("+")[:-1]
        return mods == [name for _, name in _MODS if name in mods]
    seq = QKeySequence(key)
    return seq.count() == 1 and seq[0].key() != Qt.Key.Key_unknown and seq.toString() == key


def display_keys(keys):
    labels = {"MouseLeft": tr("鼠标左键"), "MouseRight": tr("鼠标右键"), "MouseMiddle": tr("鼠标中键"),
              "MouseBack": tr("鼠标后退键"), "MouseForward": tr("鼠标前进键")}
    return " / ".join(k[:k.rfind("+") + 1] + labels[k.rsplit("+", 1)[-1]] if is_mouse(k)
                      else QKeySequence(k).toString(QKeySequence.SequenceFormat.NativeText) for k in keys)


def load_bindings(settings):
    result = defaults()
    try:
        overrides = json.loads(settings.value(KEY_SHORTCUTS, "{}") or "{}")
    except (TypeError, ValueError):
        return result
    if isinstance(overrides, dict):
        for command, keys in overrides.items():
            if command in result and isinstance(keys, list) and all(valid_binding(k) for k in keys):
                result[command] = tuple(dict.fromkeys(keys))
    claimed = [key for keys in result.values() for key in keys]
    if len(claimed) != len(set(claimed)):
        return defaults()
    return result


def save_bindings(settings, bindings):
    original = defaults()
    overrides = {key: value for key, value in bindings.items() if value != original[key]}
    settings.set_value(KEY_SHORTCUTS, json.dumps(overrides, separators=(",", ":")))


def sequences(keys):
    return [QKeySequence(k) for k in keys if not is_mouse(k)]


class WorkspaceBindings(QObject):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.catalog = commands()
        self.reload()

    def reload(self):
        self.pressed = None
        self.context_position = None
        self.keys = load_bindings(self.window.settings)
        self.mouse = {key: cmd for cmd in self.catalog for key in self.keys[cmd.id] if is_mouse(key)}
        app = QApplication.instance()
        app.removeEventFilter(self)
        self._play_keys = sequences(self.keys["play"])
        self._composing = False
        app.installEventFilter(self)
        for cmd in self.catalog:
            action = getattr(self.window, "act_" + cmd.id, None)
            if action is not None and cmd.scope in ("window", "trees", "target_tree"):
                action.setShortcuts(sequences(self.keys[cmd.id]))
        for i in range(self.window._tabs.count()):
            self.apply_tab(self.window._tabs.widget(i))

    def apply_tab(self, tab):
        target = tab.target_panel
        for tree in (target.view, tab.source_panel.view):
            tree.set_tree_bindings(self.keys)
        target.batch_action.setShortcuts(sequences(self.keys["batch"]))
        target.batch_action.setToolTip(tr("批量重命名") + self._hint("batch"))
        for widget, command in ((target._shortcut_rename, "rename"), (target._shortcut_delete, "delete"),
                                (target._shortcut_play, "play"), (tab.preview_panel._shortcut_space, "play")):
            # Workspace playback is routed once by the filter, including fullscreen video.
            widget.setKeys([] if command == "play" else sequences(self.keys[command]))

    def _hint(self, command):
        hint = display_keys(self.keys[command])
        return f" ({hint})" if hint else ""

    def _play_key(self, widget, event):
        if not isinstance(widget, QWidget) or not self._play_keys:
            return False
        key = QKeySequence(event.keyCombination())
        if key not in self._play_keys or self._composing:
            return False
        if QApplication.activeModalWidget() or QApplication.activePopupWidget():
            return False
        tab = self.window.current_tab()
        if tab is None:
            return False
        preview = tab.preview_panel
        if widget.window() not in (self.window, preview._video._video):
            return False
        focus = QApplication.focusWidget() or widget
        if isinstance(focus, QAbstractSpinBox) or (
            isinstance(focus, (QLineEdit, QTextEdit, QPlainTextEdit)) and not focus.isReadOnly()
        ) or (isinstance(focus, QComboBox) and focus.isEditable()):
            return False
        # Only bare Space extends beyond the playback and tree workspaces.
        if key != QKeySequence(Qt.Key.Key_Space) and not (
                tab.target_panel.isAncestorOf(widget) or preview.isAncestorOf(widget)
                or widget in (tab.target_panel, preview, preview._video._video)):
            return False
        event.accept()
        if event.type() == QEvent.Type.KeyPress and not event.isAutoRepeat():
            preview.toggle_playback()
        return True

    def eventFilter(self, widget, event):
        kind = event.type()
        if kind == QEvent.Type.InputMethod:
            self._composing = bool(event.preeditString())
        elif kind == QEvent.Type.FocusOut:
            self._composing = False
        elif kind in (QEvent.Type.ShortcutOverride, QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
            return self._play_key(widget, event)
        if kind not in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick,
                        QEvent.Type.MouseButtonRelease, QEvent.Type.ContextMenu):
            return False
        if not isinstance(widget, QWidget) or widget.window() is not self.window:
            return False
        if kind == QEvent.Type.ContextMenu:
            if event.reason() == QContextMenuEvent.Reason.Mouse and self.context_position == event.globalPos():
                self.context_position = None
                return True
            return False
        if not event.spontaneous() or QApplication.activeModalWidget() or QApplication.activePopupWidget():
            return False
        if kind == QEvent.Type.MouseButtonRelease:
            consumed = self.pressed == event.button()
            self.pressed = None
            return consumed
        self.context_position = None
        cmd = self.mouse.get(mouse_binding(event))
        if cmd is None:
            return False
        tab = self.window.current_tab()
        if tab is None:
            return False
        target, source, preview = tab.target_panel, tab.source_panel, tab.preview_panel
        def inside(owner):
            return widget is owner or owner.isAncestorOf(widget)
        if cmd.scope == "window":
            action = getattr(self.window, "act_" + cmd.id)
            if not action.isEnabled():
                return False
            action.trigger()
        elif cmd.scope in ("trees", "target_tree"):
            tree = target.view if inside(target.view) else source.view if inside(source.view) else None
            if tree is None or (cmd.scope == "target_tree" and tree is not target.view):
                return False
            if cmd.id == "select_all":
                tree.select_directory_or_all()
            elif cmd.id == "copy":
                tree.copy_requested.emit()
            else:
                tree.paste_requested.emit()
        elif cmd.scope == "target" and inside(target):
            if cmd.id == "batch":
                target.batch_action.trigger()
            elif cmd.id == "rename":
                target.rename_current()
            else:
                target.delete_selected()
        elif cmd.scope == "playback" and (inside(target) or inside(preview)):
            preview.toggle_playback()
        else:
            return False
        self.pressed = event.button()
        if self.pressed == Qt.MouseButton.RightButton:
            self.context_position = event.globalPosition().toPoint()
        return True
