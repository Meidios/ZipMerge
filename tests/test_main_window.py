"""主窗口单元测试：标签页生命周期、布局切换、撤销联动与主题持久化。

Qt 走离屏平台；QSettings 使用独立的 `ZipMergeTest` 组织，避免污染真实 HKCU。
"""

from __future__ import annotations

import os
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import (  # noqa: E402
    QByteArray,
    QEventLoop,
    QItemSelectionModel,
    QMimeData,
    QPoint,
    QPointF,
    QTimer,
    Qt,
)
from PySide6.QtGui import QDropEvent  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QTabBar  # noqa: E402

from zipmerge.engine import create_archive  # noqa: E402
from zipmerge.ui.design import ThemeService  # noqa: E402
from zipmerge.ui.drag_export import LazyFileMimeData  # noqa: E402
from zipmerge.ui.main_window import (  # noqa: E402
    LAYOUT_BOTTOM,
    LAYOUT_COLUMNS,
    MainWindow,
    WORKSPACE_GAP,
    _format_sizes,
    _parse_sizes,
)
from zipmerge.ui.target_model import MIME_NODES  # noqa: E402
from zipmerge.util.settings import (  # noqa: E402
    KEY_LAYOUT,
    KEY_LAYOUT_SIZES,
    KEY_PREVIEW_PANEL_VISIBLE,
    KEY_SOURCE_PANEL_VISIBLE,
    KEY_TEMP_CLEAN_ON_CLOSE,
    KEY_TEMP_ROOT,
    KEY_THEME_MODE,
    KEY_WINDOW_GEOMETRY,
    Settings,
)

_app: QApplication | None = None


def setUpModule() -> None:  # noqa: N802 - unittest 约定
    global _app
    _app = QApplication.instance() or QApplication([])


class SizeCodecTests(unittest.TestCase):
    def test_roundtrip(self) -> None:
        sizes = {LAYOUT_COLUMNS: [300, 520, 380], LAYOUT_BOTTOM: [440, 240]}
        self.assertEqual(_parse_sizes(_format_sizes(sizes)), sizes)

    def test_parse_ignores_garbage(self) -> None:
        self.assertEqual(_parse_sizes("nonsense;columns:1,2,x"), {"columns": [1, 2]})
        self.assertEqual(_parse_sizes(None), {})


class MainWindowTests(unittest.TestCase):
    def _wait_until(self, predicate, timeout_ms):
        # Run the event dispatcher as in the app. Repeated qWait calls can
        # leave expired Windows timers undelivered after a modal test.
        loop = QEventLoop()
        poll = QTimer(loop)
        poll.timeout.connect(lambda: loop.quit() if predicate() else None)
        poll.start(10)
        QTimer.singleShot(timeout_ms, loop, loop.quit)
        if not predicate():
            loop.exec()
        self.assertTrue(predicate())

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="zipmerge-window-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.settings = Settings("ZipMergeTest", "ZipMergeTest")
        self.settings.clear()
        self.addCleanup(self.settings.clear)
        self.settings.set_value(KEY_TEMP_ROOT, str(self.tmp / "temp"))
        self.theme = ThemeService()
        self.window = MainWindow(settings=self.settings, theme=self.theme)
        self.addCleanup(self.window.deleteLater)
        self.addCleanup(self.window.close)
        self.addCleanup(setattr, self.window, "_close_choice", lambda pending: "discard")

    def test_saved_shortcuts_update_existing_tabs_new_tabs_and_real_input(self):
        from zipmerge.ui.settings_dialog import SettingsDialog
        window = self.window
        window.show()
        window.activateWindow()
        _app.processEvents()
        first = window.current_tab()
        def edit():
            dialog = _app.activeModalWidget()
            dialog.shortcut_page.bindings.update(new_tab=("Ctrl+J", "Alt+MouseMiddle"), rename=("F6",))
            dialog.accept()
        QTimer.singleShot(0, edit)
        with mock.patch.object(SettingsDialog, "_apply_integration", lambda self: None):
            window._open_settings("shortcuts")
        window.activateWindow()
        _app.processEvents()
        self.assertEqual(first.target_panel._shortcut_rename.key().toString(), "F6")
        self.assertEqual(window.act_new_tab.shortcut().toString(), "Ctrl+J")
        view = first.target_panel.view
        view.setFocus()
        QTest.keyClick(view, Qt.Key.Key_T, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(window._tabs.count(), 1)
        QTest.keyClick(view, Qt.Key.Key_J, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(window._tabs.count(), 2)
        second = window.current_tab()
        self.assertEqual(second.target_panel._shortcut_rename.key().toString(), "F6")
        QTest.mouseClick(second.target_panel.view.viewport(), Qt.MouseButton.MiddleButton, Qt.KeyboardModifier.AltModifier)
        self.assertEqual(window._tabs.count(), 3)

    def _archive(self, name: str = "包A", text: str = "内容\n") -> Path:
        src = self.tmp / f"{name}-src"
        src.mkdir(parents=True, exist_ok=True)
        (src / "文件.txt").write_text(text, encoding="utf-8")
        archive = self.tmp / f"{name}.zip"
        create_archive(archive, "zip", src)
        return archive

    # ---- 标签页 -----------------------------------------------------
    def test_starts_with_one_tab(self) -> None:
        self.assertEqual(self.window._tabs.count(), 1)
        self.assertIsNotNone(self.window.current_tab())

    def test_caption_gear_and_workspace_status_keep_existing_actions(self) -> None:
        self.assertEqual([b.defaultAction() for b in self.window._history_buttons],
                         [self.window.act_undo, self.window.act_redo])
        self.assertNotIn(self.window.act_undo, self.window._toolbar.actions())
        self.assertIs(self.window.settings_button.defaultAction(), self.window.act_settings)
        self.assertEqual(self.window.settings_button.accessibleName(), "设置")
        status = self.window.statusBar()
        self.assertTrue(self.window._toolbar.isAncestorOf(status))
        status.showMessage("已保存")
        self.assertEqual(status.currentMessage(), "已保存")
        status.clearMessage()
        self.assertIn("0 个源包", self.window._status_label.text())

    def test_workspace_cards_have_uniform_outer_and_inner_gaps(self) -> None:
        tab = self.window.current_tab()
        self.assertEqual(tab._layout.contentsMargins().left(), WORKSPACE_GAP)
        self.assertEqual(tab._layout.contentsMargins().top(), WORKSPACE_GAP)
        self.assertEqual(tab._layout.contentsMargins().right(), WORKSPACE_GAP)
        self.assertEqual(tab._layout.contentsMargins().bottom(), WORKSPACE_GAP)
        self.assertEqual(tab._layout.spacing(), WORKSPACE_GAP)

    def test_workspace_space_holding_text_modal_and_custom_play(self):
        from PySide6.QtCore import QEvent
        from PySide6.QtGui import QKeyEvent
        from PySide6.QtWidgets import QDialog
        from zipmerge.ui.shortcuts import save_bindings
        w = self.window
        w.show()
        w.activateWindow()
        tab = w.current_tab()
        preview = tab.preview_panel
        calls = []
        preview.toggle_playback = lambda: calls.append(1)
        edit = tab.export_bar._project_edit
        for widget in (tab.target_panel.view, tab.source_panel.view, tab.export_bar._export_button,
                       tab.export_bar._format_combo, w.settings_button):
            widget.setFocus()
            _app.processEvents()
            calls.clear()
            for repeat in (False, True, True, True):
                _app.sendEvent(widget, QKeyEvent(QEvent.KeyPress, Qt.Key_Space, Qt.NoModifier, " ", repeat))
            QTest.keyRelease(widget, Qt.Key_Space)
            self.assertEqual(calls, [1])
        edit.setFocus()
        QTest.keyClick(edit, Qt.Key_Space)
        self.assertEqual(edit.text(), " ")
        dialog = QDialog(w)
        dialog.setModal(True)
        dialog.show()
        QTest.keyClick(dialog, Qt.Key_Space)
        dialog.reject()
        self.assertEqual(calls, [1])
        save_bindings(w.settings, {**w.shortcuts.keys, "play": ("F8",)})
        w.shortcuts.reload()
        view = tab.target_panel.view
        w.activateWindow()
        view.setFocus()
        _app.processEvents()
        QTest.keyClick(view, Qt.Key_Space)
        self.assertEqual(calls, [1])
        QTest.keyClick(view, Qt.Key_F8)
        self.assertEqual(calls, [1, 1])

    def test_playback_excludes_preedit_and_popups(self):
        from PySide6.QtGui import QInputMethodEvent
        w = self.window
        w.show()
        w.activateWindow()
        tab = w.current_tab()
        view = tab.target_panel.view
        view.setFocus()
        _app.processEvents()
        with mock.patch.object(tab.preview_panel, "toggle_playback") as toggle:
            _app.sendEvent(view, QInputMethodEvent("正在输入", []))
            QTest.keyClick(view, Qt.Key.Key_Space)
            _app.sendEvent(view, QInputMethodEvent())
            combo = tab.export_bar._format_combo
            combo.showPopup()
            _app.processEvents()
            self.assertIsNotNone(_app.activePopupWidget())
            QTest.keyClick(combo.view(), Qt.Key.Key_Space)
            combo.hidePopup()
            toggle.assert_not_called()

    def test_edit_actions_follow_selection_and_source_focus(self):
        w = self.window
        w.show()
        w.activateWindow()
        tab = w.current_tab()
        panel = tab.target_panel
        actions = (w.act_copy, w.act_cut, w.act_paste, w.act_delete, w.act_rename,
                   w.act_flatten, w.act_flatten_depth, w.act_locate)
        self.assertFalse(any(action.isEnabled() for action in actions))
        wrap = tab.session.import_archive(self._archive())
        tab.source_panel.refresh()
        _app.processEvents()
        panel.view.setFocus()
        panel.view.setCurrentIndex(panel.model.index_for_node(wrap))
        _app.processEvents()
        self.assertTrue(all(x.isEnabled() for x in actions if x != w.act_paste))
        tab.export_bar._project_edit.setFocus()
        self.assertFalse(w.act_delete.isEnabled())
        self.assertFalse(w.act_cut.isEnabled())
        tab.source_panel.view.setFocus()
        tab.source_panel.view.setCurrentIndex(tab.source_panel.model.index(0, 0))
        _app.processEvents()
        self.assertTrue(w.act_copy.isEnabled())
        self.assertFalse(w.act_delete.isEnabled())
        panel.view.setFocus()
        panel.view.setCurrentIndex(panel.model.index_for_node(next(wrap.iter_files())))
        self.assertFalse(w.act_flatten.isEnabled())
        w.act_cut.trigger()
        self.assertTrue(w.act_paste.isEnabled())
        tab.session.delete(panel.selected_nodes())
        self.assertFalse(w.act_paste.isEnabled())

    def test_disk_estimate_coalesces_and_rejects_stale_results(self):
        tab = self.window.current_tab()
        folder = self.tmp / "音效文件夹"
        folder.mkdir()
        (folder / "测试.wav").write_bytes(b"123")
        bar = tab.export_bar
        tab.session.import_disk_paths([folder])
        old = bar._scan_cancel
        for i in range(3):
            tab.session.new_folder(tab.session.root, str(i))
        self.assertTrue(bar._scan_timer.isActive())
        self._wait_until(lambda: not bar._estimating, 1200)
        self.assertFalse(bar._estimating)
        bar._disk_estimated(old, 99, 100)
        self.assertEqual((bar._estimated_file_count, bar._estimated_size), (1, 3))

    def test_isolated_drafts_shared_templates_and_unique_labels(self):
        from zipmerge.ui.settings_dialog import SettingsDialog
        w = self.window
        w.show()
        _app.processEvents()
        a = w.current_tab()
        first = a.export_bar
        first._project_edit.setText("项目甲")
        first._dir_edit.setText(str(self.tmp / "甲"))
        first._on_dir_text_edited("")
        first._on_dir_changed()
        second = w.new_tab().export_bar
        self.assertEqual(second.fields().project, "")
        second._project_edit.setText("项目乙")
        second._format_combo.setCurrentIndex(second._format_combo.findData("7z"))
        second.save_template("乙方案")
        self.assertGreaterEqual(first._template_combo.findData("乙方案"), 0)
        before = [bar.draft_signature() for bar in (first, second)]
        def edit():
            dialog = _app.activeModalWidget()
            dialog._output_edit.setText(str(self.tmp / "新默认"))
            dialog.accept()
        QTimer.singleShot(0, edit)
        with mock.patch.object(SettingsDialog, "_apply_integration", lambda self: None):
            w._open_settings("general")
        self.assertEqual([bar.draft_signature() for bar in (first, second)], before)
        self.assertEqual(w.new_tab().export_bar.output_directory(), self.tmp / "新默认")
        w._close_tab(1)
        w.new_tab()
        self.assertEqual(len({tab.session.name for tab in w._workspaces()}), 3)

    def test_close_guards_export_failure_undo_and_multiple_sessions(self):
        w = self.window
        a = w.current_tab()
        a.session.new_folder(a.session.root, "甲")
        self.assertTrue(w._tabs.tabText(0).endswith("*"))
        with mock.patch.object(w, "_close_choice", return_value="cancel"):
            w._close_tab(0)
        self.assertIs(a, w.current_tab())
        b = w.new_tab()
        b.session.new_folder(b.session.root, "乙")
        with mock.patch.object(w, "_close_choice", return_value="export") as ask, \
             mock.patch("zipmerge.ui.main_window.run_export_dialog", side_effect=[object(), None]):
            self.assertFalse(w.close())
            ask.assert_called_once_with([a, b])
        self.assertFalse(a.dirty)
        self.assertTrue(b.dirty)
        self.assertEqual(w._tabs.count(), 2)
        a.session.new_folder(a.session.root, "另一个")
        self.assertTrue(a.dirty)
        a.session.undo.undo()
        self.assertFalse(a.dirty)
        a.export_bar._project_edit.setText("改名")
        self.assertTrue(a.dirty)
        with mock.patch.object(w, "_close_choice", return_value="discard"):
            w._close_tab(1)
        self.assertEqual(w._tabs.count(), 1)

    def test_reattach_and_reveal_without_relisting(self):
        from zipmerge.engine.sevenzip import ArchiveListing, ArchiveEntry
        tab = self.window.current_tab()
        path = self.tmp / "中文素材.zip"
        node = tab.session.mount_archive(path, ArchiveListing([ArchiveEntry("招式.wav")]))
        tab.session.undo.undo()
        with mock.patch("zipmerge.core.session.list_with_info", side_effect=AssertionError):
            for _ in range(2):
                tab.source_panel.add_archives([path])
                _app.processEvents()
                self.assertEqual(tab.session.root.children, [node])
                self.assertIs(tab.target_panel.current_node(), node)

    def test_new_and_close_tabs(self) -> None:
        second = self.window.new_tab()
        self.assertEqual(self.window._tabs.count(), 2)
        self.assertIs(self.window.current_tab(), second)

        self.window._close_tab(self.window._tabs.indexOf(second))
        self.assertEqual(self.window._tabs.count(), 1)

        self.window._close_tab(0)
        # 关掉最后一个标签会自动补一个新会话
        self.assertEqual(self.window._tabs.count(), 1)
        self.assertIsNotNone(self.window.current_tab())

    def test_tab_strip_collapses_without_losing_status_or_the_remaining_session(self) -> None:
        window = self.window
        window.show()
        _app.processEvents()
        tabs, status = window._tabs, window.statusBar()
        bar = tabs.tabBar()
        first = window.current_tab()
        self.assertFalse(bar.isVisible())
        self.assertEqual(first.mapTo(tabs, QPoint()).y(), 0)
        self.assertTrue(status.isVisible())
        toolbar_width = window._toolbar.sizeHint().width()
        window.act_new_tab.trigger()
        _app.processEvents()
        second = window.current_tab()
        self.assertTrue(bar.isVisible())
        self.assertIs(tabs.cornerWidget(), status)
        self.assertGreater(status.height(), 0)
        self.assertTrue(tabs.rect().contains(status.geometry()))
        self.assertGreater(second.mapTo(tabs, QPoint()).y(), 0)

        message = "正在处理选中的文件 " * 25
        status.showMessage(message)
        bar.moveTab(0, 1)
        close = bar.tabButton(tabs.indexOf(first), QTabBar.ButtonPosition.RightSide)
        self.assertGreaterEqual(close.width(), 32)
        point = close.mapTo(window, close.rect().center())
        QTest.mouseClick(window.windowHandle(), Qt.MouseButton.LeftButton, pos=point)
        _app.processEvents()
        self.assertEqual(tabs.count(), 1)
        self.assertIs(window.current_tab(), second)
        self.assertFalse(bar.isVisible())
        self.assertEqual(second.mapTo(tabs, QPoint()).y(), 0)
        self.assertTrue(window._toolbar.isAncestorOf(status))
        self.assertTrue(status.isVisible())
        self.assertEqual(status.currentMessage(), message)
        self.assertEqual(window._toolbar.sizeHint().width(), toolbar_width)
        status.clearMessage()
        self.assertTrue(window._status_label.isVisible())

        window.act_close_tab.trigger()
        _app.processEvents()
        self.assertEqual(tabs.count(), 1)
        self.assertIsNot(window.current_tab(), second)
        self.assertFalse(bar.isVisible())

    def test_closing_tab_always_cleans_delivery_when_other_temp_files_are_kept(self) -> None:
        self.settings.set_value(KEY_TEMP_CLEAN_ON_CLOSE, False)
        tab = self.window.current_tab()
        session_dir = tab.session.temp_dir
        archive = tab.session.create_temporary_output("客户包.zip")
        archive.write_bytes(b"data")
        tab.session.commit_temporary_archive(archive)

        self.window._close_tab(0)

        self.assertTrue(session_dir.exists())
        self.assertFalse(archive.exists())
        self.assertFalse(tab.session.deliveries_dir.exists())

    def test_closing_window_cleans_deliveries_from_every_tab(self) -> None:
        self.settings.set_value(KEY_TEMP_CLEAN_ON_CLOSE, False)
        tabs = [self.window.current_tab(), self.window.new_tab()]
        archives: list[Path] = []
        for index, tab in enumerate(tabs):
            archive = tab.session.create_temporary_output(f"客户包{index}.zip")
            archive.write_bytes(b"data")
            tab.session.commit_temporary_archive(archive)
            archives.append(archive)

        self.window.close()

        self.assertTrue(all(not archive.exists() for archive in archives))
        self.assertTrue(all(tab.session.temp_dir.exists() for tab in tabs))

    # ---- 会话联动 ---------------------------------------------------
    def test_import_refreshes_views_and_enables_undo(self) -> None:
        tab = self.window.current_tab()
        tab.session.import_archive(self._archive())
        _app.processEvents()

        self.assertTrue(tab.session.has_content)
        self.assertGreater(tab.target_panel.model.rowCount(), 0)
        self.assertTrue(tab.export_bar.base_name())
        self.assertTrue(self.window.act_undo.isEnabled())
        self.assertFalse(self.window.act_redo.isEnabled())
        self.assertIn("1 个源包", self.window._status_label.text())

    def test_temporary_export_commits_result_without_success_dialog(self) -> None:
        tab = self.window.current_tab()
        tab.session.import_archive(self._archive())
        calls: list[tuple[Path, bool]] = []

        def fake_run(_parent, _session, options, *, show_success=True):
            options.output_path.parent.mkdir(parents=True, exist_ok=True)
            options.output_path.write_bytes(b"archive")
            calls.append((options.output_path, show_success))
            return SimpleNamespace(output_path=options.output_path)

        with mock.patch("zipmerge.ui.main_window.run_export_dialog", side_effect=fake_run):
            tab._run_temporary_export()

        self.assertEqual(len(calls), 1)
        self.assertFalse(calls[0][1])
        self.assertEqual(tab.session.temporary_archive, calls[0][0].resolve())
        self.assertEqual(tab.export_bar._temporary_card.archive_path, calls[0][0].resolve())
        self.assertTrue(tab.export_bar._temporary_card.is_draggable)

        tab.session.new_folder(tab.session.root, "新增内容")
        _app.processEvents()
        self.assertEqual(tab.export_bar._temporary_card.state, "stale")
        self.assertFalse(tab.export_bar._temporary_card.is_draggable)

    def test_cancelled_regeneration_keeps_previous_stale_archive(self) -> None:
        tab = self.window.current_tab()
        tab.session.import_archive(self._archive())
        previous = tab.session.create_temporary_output("旧包.zip")
        previous.write_bytes(b"old")
        tab.session.commit_temporary_archive(previous)
        tab.export_bar.set_temporary_archive(previous)
        tab.export_bar.mark_temporary_archive_stale()

        with mock.patch("zipmerge.ui.main_window.run_export_dialog", return_value=None):
            tab._run_temporary_export()

        self.assertEqual(tab.session.temporary_archive, previous.resolve())
        self.assertTrue(previous.exists())
        self.assertEqual(tab.export_bar._temporary_card.state, "stale")
        generations = [path for path in tab.session.deliveries_dir.iterdir() if path.is_dir()]
        self.assertEqual(generations, [previous.parent])

    def test_undo_redo_actions(self) -> None:
        tab = self.window.current_tab()
        tab.session.import_archive(self._archive())
        _app.processEvents()

        self.window._action_undo()
        _app.processEvents()
        self.assertFalse(tab.session.has_content)
        self.assertTrue(self.window.act_redo.isEnabled())

        self.window._action_redo()
        _app.processEvents()
        self.assertTrue(tab.session.has_content)
        self.assertTrue(self.window.act_undo.isEnabled())

    def test_narrow_workspace_keeps_manual_column_and_complete_tooltip(self):
        window = self.window
        window.resize(840, 610)
        window.show()
        tab = window.current_tab()
        name = "战斗音效_超长文件名_第七版_English_002.wav"
        tab.session.new_folder(tab.session.root, name)
        _app.processEvents()
        view = tab.target_panel.view
        for tree in (tab.source_panel.view, view):
            self.assertEqual(tree.textElideMode(), Qt.TextElideMode.ElideMiddle)
            self.assertEqual(tree.horizontalScrollBar().maximum(), 0)
        self.assertIn(name, view.model().index(0, 0).data(Qt.ItemDataRole.ToolTipRole))
        self.assertGreater(view.columnWidth(0), view.viewport().width() * 0.72)
        view.setColumnWidth(0, 165)
        window.resize(1200, 700)
        _app.processEvents()
        self.assertEqual(view.columnWidth(0), 165)
        for field in tab.export_bar._fields().values():
            self.assertTrue(field.accessibleName())
            self.assertTrue(field.toolTip())

    def test_confirm_close_does_not_discard_new_explorer_request(self):
        window = self.window
        first = window.current_tab()
        first.session.new_folder(first.session.root, "待交付")
        second = window.new_tab()

        def change_while_open(pending):
            self.assertEqual(pending, [first])
            second.session.new_folder(second.session.root, "新请求")
            return "discard"

        with mock.patch.object(window, "_close_choice", side_effect=change_while_open):
            self.assertFalse(window._confirm_close(window._workspaces()))
        self.assertTrue(second.dirty)

    def test_install_requires_allowed_close_and_a_fresh_verification(self):
        from PySide6.QtCore import QStandardPaths
        from tests.test_updates import metadata, parse, policy, BODY

        window = self.window
        window.show()
        tab = window.current_tab()
        tab.session.new_folder(tab.session.root, "待交付")
        u = window.updates
        self.enterContext(mock.patch.object(QStandardPaths, "writableLocation", return_value=str(self.tmp)))
        u.policy = policy()
        u.release = parse(metadata("1.0.0"))
        u.cache_path.parent.mkdir(parents=True)
        u.cache_path.write_bytes(b"X" * len(BODY))
        u._transition("ready", "ready")

        from zipmerge.ui import update_checker
        ticket = mock.Mock()
        with mock.patch.object(update_checker, "prepare", return_value=ticket) as prepare:
            window.restart.request()
            self._wait_until(lambda: not u.busy, 3000)
            self.assertEqual(u.state, "failed")
            self.assertTrue(window.isVisible())
            prepare.assert_not_called()
            u.cache_path.write_bytes(BODY)
            u._transition("ready", "ready")
            window.restart.request()
            tab.session.new_folder(tab.session.root, "复验期间有新操作")
            self._wait_until(lambda: not u.busy, 3000)
            self.assertTrue(window.isVisible())
            ticket.finish.assert_called_once_with(False)
            self.assertEqual(u.state, "blocked")

    def test_motion_off_keeps_drop_feedback_and_immediate_panel_changes(self):
        from zipmerge.ui.design.motion import drop_feedback, set_animations_enabled
        self.addCleanup(set_animations_enabled, None)
        set_animations_enabled(False)
        self.window.show()
        tab = self.window.current_tab()
        tab.set_panel_visible("preview", False)
        self.assertTrue(tab.preview_panel.isHidden())
        self.window.statusBar().showMessage("任务完成")
        self.assertIsNone(self.window.statusBar().graphicsEffect())
        viewport = tab.target_panel.view.viewport()
        drop_feedback(viewport, True)
        self.assertTrue(viewport._drop_outline.isVisible())
        self.assertIsNone(viewport._drop_outline.graphicsEffect())
        self.assertTrue(viewport._drop_outline.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents))
        drop_feedback(viewport, False)
        self.assertIsNone(viewport._drop_outline)

    def test_empty_session_highlights_add_and_disables_delivery(self) -> None:
        tab = self.window.current_tab()
        add = self.window._toolbar.widgetForAction(self.window.act_add)
        for has_content in (False, True, False):
            self.assertEqual(add.property("emptySession"), not has_content)
            for action in (self.window.act_export, tab.export_bar._export_button, tab.export_bar._temporary_button):
                self.assertEqual(action.isEnabled(), has_content)
            if has_content:
                self.window._action_undo()
            elif not tab.session.undo.can_redo:
                tab.session.new_folder(tab.session.root, "交付")
            _app.processEvents()

    def test_internal_tree_drop_on_window_never_requests_file_urls(self) -> None:
        internal = QMimeData()
        internal.setData(MIME_NODES, b"[1]")
        prepare = mock.Mock(return_value=(self.tmp / "不应物化.txt",))
        mime = LazyFileMimeData(internal, prepare)
        event = QDropEvent(
            QPointF(5, 5),
            Qt.DropAction.CopyAction,
            mime,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )

        self.window.dropEvent(event)

        prepare.assert_not_called()
        self.assertFalse(event.isAccepted())

    # ---- 主题下发 ---------------------------------------------------
    def test_first_tab_receives_theme_palette(self) -> None:
        # 面板构造时默认深色。旧版强调色和密度不得覆盖新主题。
        self.settings.set_value("appearance/accent", "#123456")
        self.settings.set_value("appearance/density", "compact")
        self.settings.set_value(KEY_THEME_MODE, "light")
        window = MainWindow(settings=self.settings, theme=ThemeService())
        self.addCleanup(window.deleteLater)
        self.addCleanup(window.close)
        tab = window.current_tab()
        palette = window.theme.palette()
        self.assertEqual(palette.mode, "light")
        self.assertEqual(palette.accent, "#1C6096")
        self.assertEqual(window.theme.metrics().row_height, 32)
        self.assertEqual(tab.preview_panel._palette, palette)
        self.assertEqual(tab.preview_panel._audio._palette, palette)

        fresh = window.new_tab()
        self.assertEqual(fresh.source_panel._palette, palette)
        self.assertEqual(fresh.target_panel._palette, palette)
        self.assertEqual(fresh.preview_panel._palette, palette)
        window.theme.set_font_scale(120)
        self.assertEqual(self.settings.value("appearance/density"), "compact")

    # ---- 布局 -------------------------------------------------------
    def test_layout_switch_rebuilds_splitter(self) -> None:
        tab = self.window.current_tab()
        self.assertEqual(tab._splitter.count(), 3)

        self.window._set_layout(LAYOUT_BOTTOM)
        self.assertEqual(tab.layout_mode, LAYOUT_BOTTOM)
        self.assertEqual(tab._splitter.count(), 2)
        self.assertEqual(self.settings.value(KEY_LAYOUT), LAYOUT_BOTTOM)

        self.window._set_layout(LAYOUT_COLUMNS)
        self.assertEqual(tab._splitter.count(), 3)

    def test_layout_applies_to_every_tab(self) -> None:
        first = self.window.current_tab()
        self.window._set_layout(LAYOUT_BOTTOM)
        second = self.window.new_tab()
        self.assertEqual(second.layout_mode, LAYOUT_BOTTOM)
        self.assertEqual(first._splitter.count(), 2)

    def test_toolbar_has_one_layout_toggle_instead_of_panel_switches(self) -> None:
        actions = self.window._toolbar.actions()
        self.assertIn(self.window.act_toggle_layout, actions)
        self.assertNotIn(self.window.act_show_source, actions)
        self.assertNotIn(self.window.act_show_preview, actions)

    def test_extract_action_is_shared_with_source_panel_and_tracks_selection(self) -> None:
        tab = self.window.current_tab()
        tab.session.import_archive(self._archive())
        tab.source_panel.refresh()
        self.window._sync_actions()
        self.assertFalse(self.window.act_extract.isEnabled())
        self.assertIn(self.window.act_extract, self.window._toolbar.actions())
        self.assertIs(tab.source_panel._extract_button.defaultAction(), self.window.act_extract)
        self.assertEqual(self.window.act_extract.shortcut().toString(), "Ctrl+Shift+E")

        root = tab.source_panel.model.index(0, 0)
        tab.source_panel.view.selectionModel().select(
            root,
            QItemSelectionModel.SelectionFlag.ClearAndSelect
            | QItemSelectionModel.SelectionFlag.Rows,
        )
        _app.processEvents()
        self.assertTrue(self.window.act_extract.isEnabled())

    def test_layout_toggle_action_cycles_between_the_two_presets(self) -> None:
        first = self.window.current_tab()
        second = self.window.new_tab()
        self.assertIn("当前：三栏并排", self.window.act_toggle_layout.toolTip())
        self.assertIn("两栏 + 底部预览", self.window.act_toggle_layout.toolTip())

        self.window.act_toggle_layout.trigger()
        self.assertEqual(first.layout_mode, LAYOUT_BOTTOM)
        self.assertEqual(second.layout_mode, LAYOUT_BOTTOM)
        self.assertEqual(self.settings.value(KEY_LAYOUT), LAYOUT_BOTTOM)
        self.assertTrue(self.window._layout_actions[LAYOUT_BOTTOM].isChecked())
        self.assertIn("当前：两栏 + 底部预览", self.window.act_toggle_layout.toolTip())

        self.window.act_toggle_layout.trigger()
        self.assertEqual(first.layout_mode, LAYOUT_COLUMNS)
        self.assertEqual(second.layout_mode, LAYOUT_COLUMNS)
        self.assertTrue(self.window._layout_actions[LAYOUT_COLUMNS].isChecked())

    def test_splitter_sizes_persist(self) -> None:
        tab = self.window.current_tab()
        tab._on_splitter_moved()
        stored = _parse_sizes(self.settings.value(KEY_LAYOUT_SIZES))
        self.assertEqual(stored.get(LAYOUT_COLUMNS), tab._splitter.sizes())

    def test_window_geometry_and_complete_layout_restore_after_restart(self) -> None:
        self.window.show()
        _app.processEvents()
        # 离屏 Qt 的虚拟屏幕约 800 px 宽；使用屏内尺寸，避免 restoreGeometry
        # 正常执行「把窗口压回可见区域」时改变断言值。
        self.window.resize(720, 641)
        self.window.move(1, 47)
        self.window._set_layout(LAYOUT_BOTTOM)
        _app.processEvents()
        tab = self.window.current_tab()
        tab._splitter.setSizes([430, 170])
        tab._inner_splitter.setSizes([260, 540])
        self.window._toggle_panel("preview", False)
        _app.processEvents()

        self.window.close()

        self.assertTrue(self.settings.value(KEY_WINDOW_GEOMETRY))
        self.assertFalse(self.settings.value(KEY_PREVIEW_PANEL_VISIBLE, True, type=bool))
        restored = MainWindow(settings=self.settings, theme=ThemeService())
        self.addCleanup(restored.deleteLater)
        self.addCleanup(restored.close)
        restored.show()
        _app.processEvents()
        restored_tab = restored.current_tab()
        stored_sizes = _parse_sizes(self.settings.value(KEY_LAYOUT_SIZES))

        self.assertEqual(restored.size(), self.window.size())
        self.assertEqual(restored.pos(), self.window.pos())
        self.assertEqual(restored_tab.layout_mode, LAYOUT_BOTTOM)
        self.assertEqual(restored_tab._inner_splitter.sizes(), stored_sizes["bottom_inner"])
        self.assertTrue(restored_tab.preview_panel.isHidden())
        self.assertFalse(restored.act_show_preview.isChecked())

        restored._toggle_panel("preview", True)
        _app.processEvents()
        self.assertEqual(restored_tab._splitter.sizes(), stored_sizes[LAYOUT_BOTTOM])
        self.assertFalse(restored_tab.preview_panel.isHidden())

    def test_invalid_window_geometry_falls_back_without_crashing(self) -> None:
        self.window.close()
        self.settings.set_value(KEY_WINDOW_GEOMETRY, QByteArray(b"not-a-qt-geometry"))
        self.settings.set_value(KEY_SOURCE_PANEL_VISIBLE, False)

        restored = MainWindow(settings=self.settings, theme=ThemeService())
        self.addCleanup(restored.deleteLater)
        self.addCleanup(restored.close)

        self.assertEqual(restored.size().width(), 1180)
        self.assertEqual(restored.size().height(), 720)
        self.assertTrue(restored.current_tab().source_panel.isHidden())
        self.assertFalse(restored.act_show_source.isChecked())

    def test_maximized_window_state_restores_after_restart(self) -> None:
        self.window.showMaximized()
        _app.processEvents()
        self.assertTrue(self.window.isMaximized())
        self.window.close()

        restored = MainWindow(settings=self.settings, theme=ThemeService())
        self.addCleanup(restored.deleteLater)
        self.addCleanup(restored.close)
        restored.show()
        _app.processEvents()

        self.assertTrue(restored.isMaximized())

    def test_panel_toggle_tracks_action(self) -> None:
        tab = self.window.current_tab()
        self.window._toggle_panel("preview", False)
        self.assertTrue(tab.preview_panel.isHidden())
        self.window._toggle_panel("preview", True)
        self.assertFalse(tab.preview_panel.isHidden())

        # 新标签页继承当前的显隐偏好
        self.window._toggle_panel("source", False)
        fresh = self.window.new_tab()
        self.assertTrue(fresh.source_panel.isHidden())

    # ---- 主题 -------------------------------------------------------
    def test_theme_change_persists_and_styles(self) -> None:
        self.window.theme.set_mode("dark")
        self.assertEqual(self.settings.value(KEY_THEME_MODE), "dark")
        self.assertTrue(self.window.styleSheet())

    def test_stored_theme_restored_on_startup(self) -> None:
        self.settings.set_value(KEY_THEME_MODE, "light")
        other = MainWindow(settings=self.settings, theme=ThemeService())
        self.addCleanup(other.deleteLater)
        self.addCleanup(other.close)
        self.assertEqual(other.theme.mode_preference, "light")


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
