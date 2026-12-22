"""Extend the Qt menu into the Windows caption while keeping DWM's buttons."""

from __future__ import annotations

import ctypes
from ctypes import wintypes

from PySide6.QtCore import QPoint, QRect, Qt, QTimer
from PySide6.QtGui import QColor, QGuiApplication, QPainter, QRegion
from PySide6.QtWidgets import QWidget

from .dwm import _Margins, _dwmapi, _set_attribute
from .tokens import COMFORTABLE, parse_hex

WM_NCCALCSIZE = 0x0083
WM_NCHITTEST = 0x0084
WM_NCMOUSELEAVE = 0x02A2
WM_GETTITLEBARINFOEX = 0x033F
HTCLIENT, HTCAPTION = 1, 2
HTTRANSPARENT = -1
HTMINBUTTON, HTMAXBUTTON, HTCLOSE = 8, 9, 20
HTTOP, HTTOPLEFT, HTTOPRIGHT = 12, 13, 14
STATE_SYSTEM_UNAVAILABLE, STATE_SYSTEM_INVISIBLE, STATE_SYSTEM_OFFSCREEN = 0x1, 0x8000, 0x10000
DWMWA_CAPTION_BUTTON_BOUNDS = 5
DWMWA_CAPTION_COLOR = 35
SM_CYSIZEFRAME = 33
SM_CXPADDEDBORDER = 92


class _TitleBarInfoEx(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcTitleBar", wintypes.RECT),
                ("rgstate", wintypes.DWORD * 6), ("rgrect", wintypes.RECT * 6)]


class CaptionRow(QWidget):
    """Continue the native caption color underneath the system buttons."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName("captionRow")
        self.button_width = COMFORTABLE.caption_button_width * (1 if parent.property("settingsDialog") else 3)
        self.button_height = COMFORTABLE.caption_button_height

    def paintEvent(self, event):  # noqa: N802
        super().paintEvent(event)
        if not self.window().property("integratedCaption"):
            return
        # Only the native controls need glass. The title and the strip
        # below shorter system buttons share the workspace chrome.
        buttons = QRect(self.width() - self.button_width, 0, self.button_width, self.button_height)
        with QPainter(self) as painter:
            painter.setClipRegion(QRegion(self.rect()).subtracted(QRegion(buttons)))
            painter.fillRect(self.rect(), QColor(self.window().theme.palette().chrome))

    def nativeEvent(self, event_type, message):  # noqa: N802
        if self.window().property("integratedCaption"):
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == WM_NCHITTEST:
                # A native dialog can promote this row to a child HWND. Let
                # Windows ask the top-level window about its non-client area.
                return True, HTTRANSPARENT
        return super().nativeEvent(event_type, message)


class WindowsCaption:
    def __init__(self, window, title_row, controls, dwm):
        self.window = window
        self.title_row = title_row
        self.controls = controls
        self.dwm = dwm
        self.user = ctypes.WinDLL("user32", use_last_error=True)
        self.user.DefWindowProcW.argtypes = [
            wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
        ]
        self.user.DefWindowProcW.restype = wintypes.LPARAM
        self.user.SendMessageW.argtypes = self.user.DefWindowProcW.argtypes
        self.user.SendMessageW.restype = wintypes.LPARAM
        self.dwm.DwmDefWindowProc.argtypes = [
            *self.user.DefWindowProcW.argtypes, ctypes.POINTER(wintypes.LPARAM),
        ]
        self.dwm.DwmGetWindowAttribute.argtypes = [
            wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
        ]
        self.user.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        self.user.ScreenToClient.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
        self.user.IsZoomed.argtypes = [wintypes.HWND]
        self.user.GetDpiForWindow.argtypes = [wintypes.HWND]

    @classmethod
    def attach(cls, window, title_row, controls=()):
        if QGuiApplication.platformName() != "windows":
            return None
        api = _dwmapi()
        enabled = wintypes.BOOL()
        if api is None or api.DwmIsCompositionEnabled(ctypes.byref(enabled)) or not enabled:
            return None
        # Opaque Qt backing stores paint over native caption buttons.
        window.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        window.setProperty("integratedCaption", True)
        return cls(window, title_row, controls, api)

    def apply(self, color: str) -> None:
        hwnd = int(self.window.winId())
        r, g, b = parse_hex(color)
        _set_attribute(hwnd, DWMWA_CAPTION_COLOR, r | g << 8 | b << 16)
        height = round(self.title_row.height() * self.window.devicePixelRatioF())
        margins = _Margins(0, 0, height, 0)
        self.dwm.DwmExtendFrameIntoClientArea(hwnd, ctypes.byref(margins))
        # QWidget.showEvent precedes the native show. DWM can still report
        # button positions for the initial HWND width instead of the Qt layout.
        if self.window.windowHandle().isVisible():
            self.sync_button_bounds()
        else:
            QTimer.singleShot(0, self.window, self.sync_button_bounds)

    def sync_button_bounds(self) -> None:
        """Reserve the native buttons' actual client area in Qt logical pixels."""
        if not self.window.isVisible() or self.window.isMinimized():
            return
        hwnd = int(self.window.winId())
        bounds, frame = wintypes.RECT(), wintypes.RECT()
        result = self.dwm.DwmGetWindowAttribute(
            hwnd, DWMWA_CAPTION_BUTTON_BOUNDS, ctypes.byref(bounds), ctypes.sizeof(bounds)
        )
        if result or bounds.right <= bounds.left or not self.user.GetWindowRect(hwnd, ctypes.byref(frame)):
            return
        corner = wintypes.POINT(frame.left + bounds.left, frame.top + bounds.bottom)
        if not self.user.ScreenToClient(hwnd, ctypes.byref(corner)):
            return
        ratio = self.window.devicePixelRatioF()
        corner_in_row = self.title_row.mapFrom(self.window, QPoint(round(corner.x / ratio), round(corner.y / ratio)))
        # A maximized Qt layout can retain a minimum width wider than the desktop.
        inset = max(0, self.title_row.width() - corner_in_row.x())
        layout = self.title_row.layout()
        margins = layout.contentsMargins()
        gap = COMFORTABLE.space_xs if self.window.property("settingsDialog") else 0
        if margins.right() != inset + gap:
            layout.setContentsMargins(margins.left(), margins.top(), inset + gap, margins.bottom())
        bottom = max(0, corner_in_row.y())
        if (self.title_row.button_width, self.title_row.button_height) != (inset, bottom):
            self.title_row.button_width = inset
            self.title_row.button_height = bottom
            self.title_row.update()

    def _system_button_at(self, hwnd, x: int, y: int) -> int | None:
        # Maximized custom frames can get no DWM hit even on a visible button.
        # Windows reports each button's actual screen bounds, including Restore.
        info = _TitleBarInfoEx()
        info.cbSize = ctypes.sizeof(info)
        self.user.SendMessageW(hwnd, WM_GETTITLEBARINFOEX, 0, ctypes.addressof(info))
        for index, hit in ((2, HTMINBUTTON), (3, HTMAXBUTTON), (5, HTCLOSE)):
            if info.rgstate[index] & (STATE_SYSTEM_UNAVAILABLE | STATE_SYSTEM_INVISIBLE | STATE_SYSTEM_OFFSCREEN):
                continue
            rect = info.rgrect[index]
            if rect.left <= x < rect.right and rect.top <= y < rect.bottom:
                return hit
        return None

    def handle(self, message):
        msg = wintypes.MSG.from_address(int(message))
        if msg.message == WM_NCCALCSIZE and msg.wParam:
            # Keep the system's left/right/bottom frame and maximized work area.
            rect = wintypes.RECT.from_address(msg.lParam)
            left, top = rect.left, rect.top
            self.user.DefWindowProcW(msg.hWnd, msg.message, msg.wParam, msg.lParam)
            rect.top = top + (rect.left - left if self.user.IsZoomed(msg.hWnd) else 0)
            return True, 0
        if msg.message not in (WM_NCHITTEST, WM_NCMOUSELEAVE):
            return None
        result = wintypes.LPARAM()
        if self.dwm.DwmDefWindowProc(msg.hWnd, msg.message, msg.wParam, msg.lParam, ctypes.byref(result)):
            return True, result.value
        if msg.message != WM_NCHITTEST:
            return None
        x = ctypes.c_short(msg.lParam).value
        y = ctypes.c_short(msg.lParam >> 16).value
        point = wintypes.POINT(x, y)
        self.user.ScreenToClient(msg.hWnd, ctypes.byref(point))
        ratio = self.window.devicePixelRatioF()
        pos = QPoint(round(point.x / ratio), round(point.y / ratio))
        row_pos = self.title_row.mapFrom(self.window, pos)
        if not self.title_row.rect().contains(row_pos):
            return None
        hit = self._system_button_at(msg.hWnd, x, y)
        if hit is not None:
            return True, hit
        if not self.user.IsZoomed(msg.hWnd):
            dpi = self.user.GetDpiForWindow(msg.hWnd)
            border = (self.user.GetSystemMetricsForDpi(SM_CYSIZEFRAME, dpi)
                      + self.user.GetSystemMetricsForDpi(SM_CXPADDEDBORDER, dpi))
            if point.y < border:
                if point.x < border:
                    return True, HTTOPLEFT
                if point.x >= self.window.width() * ratio - border:
                    return True, HTTOPRIGHT
                return True, HTTOP
        if any(widget.isVisible() and widget.rect().contains(widget.mapFrom(self.window, pos))
               for widget in self.controls):
            return True, HTCLIENT
        return True, HTCAPTION
