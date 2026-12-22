"""主题服务：系统明暗读取、注册表实时监听、手动覆盖。

初始值读 ``HKCU``；实时切换用 ``RegNotifyChangeKeyValue`` 后台线程监听，
不依赖 darkdetect（它只读一次）。所有注册表访问只读，不写入。
"""

from __future__ import annotations

import ctypes
import sys
import threading
import time
from ctypes import wintypes

from PySide6.QtCore import QEvent, QObject, Qt, Signal
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication, QDialog

from . import qss as qss_module
from .dwm import set_dark_titlebar
from .focus import KeyboardFocusCues
from .pointer_light import PointerLights
from .tokens import (
    DARK,
    DEFAULT_FONT_SCALE,
    LIGHT,
    Palette,
    clamp_font_scale,
    metrics_for_font_scale,
    palette_for,
    Metrics,
)

MODE_SYSTEM = "system"
THEME_MODES: tuple[str, ...] = (MODE_SYSTEM, DARK, LIGHT)

PERSONALIZE_KEY = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"

_KEY_NOTIFY = 0x0010
_REG_NOTIFY_CHANGE_LAST_SET = 0x00000004
_HKEY_CURRENT_USER = 0x80000001


def read_system_mode() -> str:
    """读系统应用主题；无法读取时按浅色处理。"""
    if sys.platform != "win32":
        return LIGHT
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, PERSONALIZE_KEY) as key:
            value, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
    except (OSError, ImportError):
        return LIGHT
    return LIGHT if int(value) else DARK


class _RegistryWatcher(threading.Thread):
    """用 ``RegNotifyChangeKeyValue`` 监听单个键；无需轮询注册表本身。"""

    def __init__(self, key_path: str, callback) -> None:
        super().__init__(daemon=True, name=f"zipmerge-regwatch:{key_path}")
        self._key_path = key_path
        self._callback = callback
        self._stop = threading.Event()

    def stop(self) -> None:
        self._stop.set()

    def run(self) -> None:
        if sys.platform != "win32":
            return
        try:
            advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        except OSError:
            return
        advapi32.RegOpenKeyExW.argtypes = [
            wintypes.HKEY,
            wintypes.LPCWSTR,
            wintypes.DWORD,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.HKEY),
        ]
        advapi32.RegOpenKeyExW.restype = ctypes.c_long
        advapi32.RegNotifyChangeKeyValue.argtypes = [
            wintypes.HKEY,
            wintypes.BOOL,
            wintypes.DWORD,
            wintypes.HANDLE,
            wintypes.BOOL,
        ]
        advapi32.RegNotifyChangeKeyValue.restype = ctypes.c_long
        advapi32.RegCloseKey.argtypes = [wintypes.HKEY]
        kernel32.CreateEventW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
        kernel32.CreateEventW.restype = wintypes.HANDLE
        kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

        root = ctypes.c_void_p(_HKEY_CURRENT_USER)
        while not self._stop.is_set():
            hkey = wintypes.HKEY()
            result = advapi32.RegOpenKeyExW(root, self._key_path, 0, _KEY_NOTIFY, ctypes.byref(hkey))
            if result != 0:
                time.sleep(1.0)
                continue
            event = kernel32.CreateEventW(None, False, False, None)
            try:
                advapi32.RegNotifyChangeKeyValue(hkey, True, _REG_NOTIFY_CHANGE_LAST_SET, event, True)
                while not self._stop.is_set():
                    if kernel32.WaitForSingleObject(event, 300) == 0:
                        self._callback()
                        break
            finally:
                kernel32.CloseHandle(event)
                advapi32.RegCloseKey(hkey)


class ThemeService(QObject):
    """主题状态源：持有明暗模式和字号，变化时发出信号。"""

    changed = Signal(object)
    metrics_changed = Signal(object)
    mode_changed = Signal(str)
    # 注册表监听线程用它把变化切回 Qt 主线程（跨线程自动排队投递）。
    _registry_signal = Signal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._mode_pref = MODE_SYSTEM
        self._preview_mode: str | None = None
        self._font_scale = DEFAULT_FONT_SCALE
        self._watcher: _RegistryWatcher | None = None
        self._palette = self._compute_palette()
        self._metrics = metrics_for_font_scale(self._font_scale)
        self._registry_signal.connect(self.refresh, Qt.ConnectionType.QueuedConnection)
        self.application = None

    def restore(self, settings) -> None:
        from ...util.settings import KEY_FONT_SCALE, KEY_THEME_MODE

        mode = settings.value(KEY_THEME_MODE, "")
        if mode in THEME_MODES:
            self.set_mode(mode)
        self.set_font_scale(settings.value(KEY_FONT_SCALE, DEFAULT_FONT_SCALE, int))

    # -- 状态读取 -------------------------------------------------------
    @property
    def mode_preference(self) -> str:
        return self._mode_pref

    @property
    def effective_mode(self) -> str:
        mode = self._preview_mode or self._mode_pref
        return read_system_mode() if mode == MODE_SYSTEM else mode

    @property
    def font_scale(self) -> int:
        """界面字号缩放百分比（PLAN 7.8「常规」组）。"""
        return self._font_scale

    def palette(self) -> Palette:
        return self._palette

    def metrics(self) -> Metrics:
        return self._metrics

    # -- 状态修改 -------------------------------------------------------
    def preview_mode(self, mode: str | None) -> None:
        """Preview without emitting the preference signal that writes settings."""
        if mode is None or mode in THEME_MODES:
            self._preview_mode = mode
            self._apply()

    def set_mode(self, mode: str) -> None:
        if mode not in THEME_MODES:
            return
        self._preview_mode = None
        if mode == self._mode_pref:
            self._apply()
            return
        self._mode_pref = mode
        self._apply()
        self.mode_changed.emit(mode)

    def set_font_scale(self, percent: object) -> None:
        """调整界面字号缩放；越界值由令牌层收敛。"""
        scale = clamp_font_scale(percent)
        if scale == self._font_scale:
            return
        self._font_scale = scale
        self._metrics = metrics_for_font_scale(self._font_scale)
        self.metrics_changed.emit(self._metrics)

    def refresh(self) -> None:
        """重新读取系统状态；有实际变化时才发信号。"""
        self._apply()

    # -- 样式 -----------------------------------------------------------
    def stylesheet(self) -> str:
        from .fonts import mono_family, ui_family
        from .icons import icons, qss_glyph_urls

        KeyboardFocusCues.install(QApplication.instance())
        PointerLights.install(QApplication.instance())
        glyph_urls = None
        try:
            if icons().loaded:
                glyph_urls = qss_glyph_urls(
                    text_color=self._palette.text_primary,
                    secondary_color=self._palette.text_secondary,
                    on_accent=self._palette.on_accent,
                    accent=self._palette.accent_edge,
                )
        except Exception:  # 无 GUI 平台插件等极端情况下降级为纯 CSS
            glyph_urls = None
        return qss_module.build_qss(
            self._palette,
            self._metrics,
            ui_family=ui_family(),
            mono_family=mono_family(),
            icon_family=icons().family,
            glyph_urls=glyph_urls,
        )

    def apply_to(self, app) -> None:
        """Share the live palette with menus, dialogs and independent Shell jobs."""
        if self.application is not app:
            self.application = app
            self.changed.connect(self._refresh_application)
            self.metrics_changed.connect(self._refresh_application)
            app.installEventFilter(self)
        self._refresh_application()

    def _refresh_application(self, *_args) -> None:
        from .fonts import ui_font

        app = self.application
        font = ui_font(self._metrics.font_body)
        # Native Qt popups derive a point-sized font from the application.
        # Widget styles use logical pixels on their own screen.
        screen = app.primaryScreen()
        dpi = screen.logicalDotsPerInchY() if screen else 96
        font.setPointSizeF(self._metrics.font_body * 72 / dpi)
        if app.font() != font:
            app.setFont(font)
        colors = self.palette()
        role = QPalette.ColorRole
        palette = QPalette()
        for key, value in {
            role.Window: colors.base, role.Base: colors.card, role.Button: colors.card,
            role.WindowText: colors.text_primary, role.Text: colors.text_primary,
            role.ButtonText: colors.text_primary, role.PlaceholderText: colors.text_secondary,
            role.Link: colors.link, role.LinkVisited: colors.link, role.Accent: colors.accent,
            role.Highlight: colors.selection_solid, role.HighlightedText: colors.text_primary,
            role.ToolTipBase: colors.tooltip, role.ToolTipText: colors.text_primary,
        }.items():
            palette.setColor(key, QColor(value))
        for key in (role.Text, role.WindowText, role.ButtonText):
            palette.setColor(QPalette.ColorGroup.Disabled, key, QColor(colors.text_disabled))
        app.setPalette(palette)
        app.setStyleSheet(self.stylesheet())
        if app.platformName() == "windows":
            for widget in app.topLevelWidgets():
                if isinstance(widget, QDialog) and widget.isVisible():
                    set_dark_titlebar(int(widget.winId()), colors.mode == DARK)

    def eventFilter(self, watched, event):
        if (event.type() == QEvent.Type.Show and isinstance(watched, QDialog)
                and self.application.platformName() == "windows"):
            set_dark_titlebar(int(watched.winId()), self.effective_mode == DARK)
        return False

    # -- 监听 -----------------------------------------------------------
    def start_watching(self) -> None:
        if self._watcher is None and sys.platform == "win32":
            self._watcher = _RegistryWatcher(PERSONALIZE_KEY, self._registry_signal.emit)
            self._watcher.start()

    def stop_watching(self) -> None:
        if self._watcher is not None:
            self._watcher.stop()
            self._watcher = None

    # -- 内部 -----------------------------------------------------------
    def _compute_palette(self) -> Palette:
        return palette_for(self.effective_mode)

    def _apply(self) -> None:
        palette = self._compute_palette()
        if palette != self._palette:
            self._palette = palette
            self.changed.emit(palette)
