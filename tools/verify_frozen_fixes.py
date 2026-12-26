"""Run repair regressions against code embedded in the actual PyInstaller EXE.

This is a development-only verifier. Application modules are loaded exclusively
from the EXE, and Qt bindings/plugins/assets from its _internal directory.
It neither installs the app nor invokes its registry/IPC startup entry point.
"""
from __future__ import annotations

import argparse
import ctypes
import importlib.abc
import importlib.util
import json
import marshal
import os
from pathlib import Path
import re
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]


class BundleLoader(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    def __init__(self, bundle):
        from PyInstaller.archive.readers import CArchiveReader
        self.bundle = bundle
        self.internal = bundle / "_internal"
        self.archive = CArchiveReader(str(bundle / "ZipMerge.exe"))
        self.pyz = self.archive.open_embedded_archive("PYZ.pyz")
        self.loaded = set()

    def find_spec(self, fullname, path=None, target=None):
        if fullname == "main":
            return importlib.util.spec_from_file_location(fullname, self.internal / "main.py", loader=self)
        if fullname.split(".")[0] not in {"zipmerge", "PySide6", "shiboken6", "PIL"}:
            return None
        if fullname not in self.pyz.toc:
            if fullname.split(".")[0] == "zipmerge":
                raise ModuleNotFoundError(f"Application module missing from frozen EXE: {fullname}")
            return None  # Extension modules are found under the bundled package path.
        package = self.pyz.toc[fullname][0] in (1, 3)
        file = self.internal.joinpath(*fullname.split("."))
        file = file / "__init__.py" if package else file.with_suffix(".py")
        spec = importlib.util.spec_from_file_location(fullname, file, loader=self,
                                                    submodule_search_locations=[str(file.parent)] if package else None)
        return spec

    def create_module(self, spec):
        return None

    def exec_module(self, module):
        name = module.__name__
        code = marshal.loads(self.archive.extract("main")) if name == "main" else self.pyz.extract(name)
        self.loaded.add(name)
        if code is not None:
            exec(code, module.__dict__)


def verify_caption_input(window):
    """Exercise both HWNDs even on desktops where the test window is obscured."""
    from ctypes import wintypes
    from PySide6.QtCore import QCoreApplication, QEvent, QPoint
    from PySide6.QtWidgets import QApplication

    caption = getattr(window, "_caption", None)
    if caption is None:
        return  # This platform uses the standard window frame.
    from zipmerge.ui.design.caption import _TitleBarInfoEx, WM_GETTITLEBARINFOEX, WM_NCHITTEST

    user = caption.user
    user.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
    user.WindowFromPoint.argtypes = [wintypes.POINT]
    user.WindowFromPoint.restype = wintypes.HWND
    user.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    user.GetAncestor.restype = wintypes.HWND
    hwnd = int(window.winId())
    row = window.menuWidget()
    child = int(row.winId())  # Opening a dialog can create this child HWND in the application.

    def screen_point(point):
        ratio = row.devicePixelRatioF()
        native = wintypes.POINT(round(point.x() * ratio), round(point.y() * ratio))
        assert user.ClientToScreen(child, ctypes.byref(native))
        return native

    original_min_width = row.minimumWidth()
    for state in ("normal", "maximized", "wide layout"):
        if state == "wide layout":
            # Also reproduce small-screen layout overflow on a large monitor.
            window.showNormal()
            QApplication.processEvents()
            row.setMinimumWidth(window.screen().availableGeometry().width() + 2 * window.settings_button.width())
        if state == "normal":
            window.showNormal()
        else:
            window.showMaximized()
        QApplication.processEvents()
        # Resizing updates the native inset and posts the caption layout for the next event turn.
        QCoreApplication.sendPostedEvents(None, QEvent.Type.LayoutRequest)
        info = _TitleBarInfoEx()
        info.cbSize = ctypes.sizeof(info)
        user.SendMessageW(hwnd, WM_GETTITLEBARINFOEX, 0, ctypes.addressof(info))
        # On a narrow desktop the midpoint of the row can be the Redo button.
        # Exercise the actual space between the history controls and Settings.
        layout = row.layout()
        space = next(layout.itemAt(i).geometry() for i in range(layout.count()) if layout.itemAt(i).spacerItem())
        drag = QPoint(space.center().x(), row.rect().center().y())
        assert space.width() > 0 and row.childAt(drag) is None, ("no draggable space", space, drag)
        points = [("drag", screen_point(drag), 2)]
        for label, control in (("menu", window.menuBar()), ("redo", window._history_buttons[-1]),
                               ("settings", window.settings_button)):
            points.append((label, screen_point(control.mapTo(row, control.rect().center())), 1))
        for label, index, expected in (("minimize", 2, 8), ("maximize/restore", 3, 9), ("close", 5, 20)):
            r = info.rgrect[index]
            assert r.right > r.left and r.bottom > r.top, (label, "missing native button")
            points.append((label, wintypes.POINT((r.left + r.right) // 2, (r.top + r.bottom) // 2), expected))
        settings = window.settings_button
        settings_right = screen_point(settings.mapTo(row, settings.rect().topRight())).x
        minimize = info.rgrect[2]
        gap = minimize.left - settings_right
        assert 0 <= gap < (minimize.right - minimize.left) / 2, (
            state, "settings must sit next to minimize", settings_right, minimize.left, gap,
        )
        for label, point, expected in points:
            position = ((point.y & 0xffff) << 16) | (point.x & 0xffff)
            assert user.SendMessageW(child, WM_NCHITTEST, 0, position) == -1, (label, "child consumed input")
            actual = user.SendMessageW(hwnd, WM_NCHITTEST, 0, position)
            assert actual == expected, (label, expected, actual, point.x, point.y, row.size(), row.devicePixelRatioF())
            receiver = user.WindowFromPoint(point)
            if receiver and user.GetAncestor(receiver, 2) == hwnd:
                assert user.SendMessageW(receiver, WM_NCHITTEST, 0, position) == expected, (label, "mouse routing")
    row.setMinimumWidth(original_min_width)
    window.showNormal()
    QApplication.processEvents()


def verify_update_ui(window, output, scale, mode):
    """Exercise the frozen update controls without making a network request."""
    from PySide6.QtWidgets import QApplication
    from zipmerge import __version__
    from zipmerge.core.updates import Installer, Release
    from zipmerge.ui.help_dialogs import UpdateOffer

    checker = window.updates
    button = window.update_button
    target = Release("1.0.0", Installer("", 64000000, ""), "更新说明 <plain text>\n" * 40, b"")
    checker.release = target
    checker.progress = 57
    for state in ("available", "downloading", "verifying", "failed", "ready", "stopping"):
        checker._transition(state, "正在停止后台任务并重启…" if state == "stopping" else "更新状态")
        QApplication.processEvents()
        assert button.isVisible() and button.isEnabled() == (not checker.busy)
        assert button.accessibleName() == button.text() and button.text()
        if state == "downloading":
            assert "57%" in button.text()
    checker.release = None
    checker._transition("idle", "")
    for cached in (False, True):
        dialog = UpdateOffer(window, target, __version__, cached=cached)
        dialog.resize(dialog.minimumWidth() if cached else dialog.width(), dialog.height())
        dialog.show()
        QApplication.processEvents()
        assert "<plain text>" in dialog.notes.toPlainText() and dialog.notes.accessibleName()
        assert dialog.notes.verticalScrollBar().maximum() > 0
        buttons = dialog.buttons.buttons()
        assert len(buttons) == 3 and any(b.isDefault() and b.text() == "稍后" for b in buttons)
        assert any(b.text() == ("重启更新" if cached else "立即更新") for b in buttons)
        for item in buttons:
            point = item.mapTo(dialog, item.rect().center())
            assert dialog.childAt(point) is item and item.width() >= item.fontMetrics().horizontalAdvance(item.text())
        kind = "ready" if cached else "offer"
        assert dialog.grab().save(str(output / f"update-{kind}-{mode}-{scale}.png"))
        dialog.reject()
        assert dialog.choice == "later"


def verify_ui(output, scale):
    from PySide6.QtCore import QSettings, QSize, QTimer
    from PySide6.QtWidgets import QApplication
    from zipmerge.engine import create_archive
    from zipmerge.ui import archive_loader
    from zipmerge.ui.design import ThemeService, icons
    from zipmerge.ui.main_window import MainWindow
    from zipmerge.ui.target_model import icon_name_for
    from zipmerge.util.settings import KEY_TEMP_ROOT, Settings

    app = QApplication([])
    if app.platformName() != "windows":
        raise AssertionError("Native Windows Qt backend required for --ui")
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="frozen-ui-", dir=output) as temporary:
        root = Path(temporary)
        settings = Settings.__new__(Settings)
        settings._store = QSettings(str(root / "settings.ini"), QSettings.Format.IniFormat)
        settings.set_value(KEY_TEMP_ROOT, str(root / "sessions"))
        settings.set_value("appearance/theme_mode", "dark")
        window = MainWindow(settings=settings, theme=ThemeService())
        window.resize(1180, 720)
        window.show()
        verify_caption_input(window)
        source = root / "中文素材"
        (source / "目录" / "空目录").mkdir(parents=True)
        (source / "音效清单.txt").write_text("frozen asset verification", encoding="utf-8")
        archives = []
        for fmt in ("zip", "7z"):
            archive = root / f"中文加密.{fmt}"
            create_archive(archive, fmt, source, password="fixture-pass")
            archives.append(str(archive))
        tab = window.current_tab()
        with mock.patch.object(archive_loader.QInputDialog, "getText", return_value=("fixture-pass", True)):
            assert tab.source_panel.add_archives(archives) == 2
        assert all(source.password == "fixture-pass" for source in tab.session.sources.values())
        assert all(icon_name_for(node) == "folder_zip" for node in tab.session.root.children)
        tab.target_panel.view.expandAll()
        ratio = window.devicePixelRatioF()
        pixmap = icons().icon("folder_zip", 20, "#FFFFFF").pixmap(QSize(20, 20), ratio)
        assert abs(pixmap.deviceIndependentSize().width() - 20) <= 0.5
        result = {"platform": app.platformName(), "visible": window.isVisible(),
                  "native_id": int(window.winId()), "dpr": ratio, "logical_icon_size": 20}
        assert result["visible"] and result["native_id"]
        completed = []

        def finish():
            assert window.grab().save(str(output / f"light-{scale}.png"))
            verify_update_ui(window, output, scale, "light")
            completed.append(True)
            with mock.patch.object(window, "_close_choice", return_value="discard"):
                window.close()

        def light():
            assert window.grab().save(str(output / f"dark-{scale}.png"))
            verify_update_ui(window, output, scale, "dark")
            window.theme.set_mode("light")
            QTimer.singleShot(100, finish)

        QTimer.singleShot(200, light)
        QTimer.singleShot(15000, app.quit)
        app.exec()
        assert completed, "Frozen UI probe did not complete"
        print(json.dumps(result))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path, default=ROOT / "dist/ZipMerge")
    parser.add_argument("--ui", action="store_true")
    parser.add_argument("--scale", default="1")
    parser.add_argument("--output", type=Path, default=ROOT / "build/frozen-verification")
    args = parser.parse_args()
    bundle = args.bundle.resolve()
    development_qt = Path(importlib.util.find_spec("PySide6").submodule_search_locations[0])
    loader = BundleLoader(bundle)
    for name in ("zipmerge.ui.archive_loader", "zipmerge.platform.native_drag"):
        assert name in loader.pyz.toc, f"Repair module missing: {name}"
    os.environ["QT_QPA_PLATFORM"] = "windows" if args.ui else "offscreen"
    os.environ["QT_SCALE_FACTOR"] = args.scale
    os.environ["QT_PLUGIN_PATH"] = str(loader.internal / "PySide6/plugins")
    handles = [os.add_dll_directory(str(directory)) for directory in
               (loader.internal, loader.internal / "PySide6", loader.internal / "shiboken6") if directory.is_dir()]
    sys.meta_path.insert(0, loader)
    sys.frozen = True
    sys._MEIPASS = str(loader.internal)
    sys.path.insert(0, str(ROOT))  # Test modules only; zipmerge cannot fall back to source.
    import zipmerge
    from PySide6 import QtCore
    expected = re.search(r'__version__ = "([^"]+)"', (ROOT / "src/zipmerge/__init__.py").read_text(encoding="utf-8"))[1]
    assert zipmerge.__version__ == expected
    assert Path(QtCore.__file__).resolve().is_relative_to(loader.internal)
    if args.ui:
        verify_ui(args.output, args.scale)
    else:
        # QtTest is a development-only helper and is correctly excluded from
        # the shipping bundle. Load just that extension from the pinned build
        # environment; the application and its Qt bindings stay in the bundle.
        handles.append(ctypes.WinDLL(str(development_qt / "Qt6Test.dll")))
        test_spec = importlib.util.spec_from_file_location("PySide6.QtTest", development_qt / "QtTest.pyd")
        test_module = importlib.util.module_from_spec(test_spec)
        sys.modules["PySide6.QtTest"] = test_module
        test_spec.loader.exec_module(test_module)
        suite = unittest.defaultTestLoader.loadTestsFromNames([
            "tests.test_recovery", "tests.test_reliability", "tests.test_export",
            "tests.test_export_runner", "tests.test_materialize", "tests.test_rar",
            "tests.test_archive_password", "tests.test_native_drag", "tests.test_design",
            "tests.test_compress_here", "tests.test_main.ParseArgsTests", "tests.test_extraction",
            "tests.test_settings_dialog", "tests.test_shell_integration",
            "tests.test_target_model", "tests.test_drag_export", "tests.test_archive_inspector",
            "tests.test_delivery_log", "tests.test_temporary_archive",
            "tests.test_batch_rename", "tests.test_batch_rename_ui",
            "tests.test_macos_cleanup",
            "tests.test_preview_volume",
            "tests.test_document_preview", "tests.test_playback_audio",
            "tests.test_preview", "tests.test_video_preview", "tests.test_waveform",
            "tests.test_tree_clipboard",
            "tests.test_updates",
            "tests.test_update_helper",
            "tests.test_language",
            "tests.test_ui.ExportBarTests",
        ])
        result = unittest.TextTestRunner(verbosity=1).run(suite)
        if not result.wasSuccessful():
            return 1
    assert "zipmerge.ui.design.icons" in loader.loaded
    print(f"Verified frozen ZipMerge {zipmerge.__version__}; {len(loader.loaded)} embedded modules; Qt from {QtCore.__file__}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
