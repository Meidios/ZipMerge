r"""设置对话框单元测试：设置页、快捷键、帮助入口及偏好保存（PLAN 7.8 / 8.5）。

注册表用例全部落在临时 HKCU 子树（Software\ZipMergeTest-<uuid>），QSettings 使用
独立的 ZipMergeTest 组织；不触碰真实 HKCU 与真实设置。
"""

from __future__ import annotations

import os
import json
import shutil
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, QSize, Qt  # noqa: E402
from PySide6.QtGui import QColor  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QDialogButtonBox, QMessageBox  # noqa: E402

from zipmerge.platform import registry  # noqa: E402
from zipmerge.platform import shell_integration as si  # noqa: E402
from zipmerge.platform.shell_integration import PROGID, ShellIntegration  # noqa: E402
from zipmerge.ui import settings_dialog as sd  # noqa: E402
from zipmerge.ui.design import ThemeService  # noqa: E402
from zipmerge.ui.settings_dialog import SettingsDialog  # noqa: E402
from zipmerge.util.paths import ARCHIVE_SUFFIXES, set_extra_archive_suffixes  # noqa: E402
from zipmerge.util.settings import (  # noqa: E402
    KEY_EXTRACT_HERE_WRAP_FLAT,
    KEY_FONT_SCALE,
    KEY_THEME_MODE,
    KEY_LAYOUT,
    KEY_OUTPUT_DIR,
    KEY_OUTPUT_FORMAT,
    KEY_PREVIEW_TEXT_LIMIT,
    KEY_PREVIEW_VIDEO_AUTO_LIMIT,
    KEY_TEMP_CLEAN_ON_CLOSE,
    KEY_SHORTCUTS, KEY_UPDATE_AUTO,
    Settings,
)

_app: QApplication | None = None


def setUpModule() -> None:  # noqa: N802 - unittest 约定
    global _app
    _app = QApplication.instance() or QApplication([])


@unittest.skipUnless(registry.available(), "需要 Windows 注册表")
class SettingsDialogTests(unittest.TestCase):
    """对话框行为：状态回显、输入校验、apply 一次性落盘。"""

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="zipmerge-settings-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        # 自定义后缀会写进进程内识别表，测试结束复位，避免污染后续用例
        self.addCleanup(set_extra_archive_suffixes, [])
        self.root = registry.hkey_current_user()
        self.prefix = rf"Software\ZipMergeTest-{uuid.uuid4().hex[:8]}"
        self.addCleanup(registry.delete_tree, self.root, self.prefix)
        self.settings = Settings("ZipMergeTest", "ZipMergeTest")
        self.settings.clear()
        self.addCleanup(self.settings.clear)
        self.theme = ThemeService()
        self.integration = ShellIntegration(
            self.settings, prefix=self.prefix, executable=r"C:\App\ZipMerge.exe", script=None
        )

    # ---- 工具 -------------------------------------------------------
    def _dialog(self) -> SettingsDialog:
        dialog = SettingsDialog(
            self.settings, self.theme, integration=self.integration, temp_root=self.tmp
        )
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.close)
        return dialog

    @staticmethod
    def _set_combo(combo, data) -> None:
        combo.setCurrentIndex(combo.findData(data))

    # ---- 结构 -------------------------------------------------------
    def test_small_dialog_pages_fit_and_cancel_remembers_only_size(self):
        from PySide6.QtWidgets import QScrollArea
        dialog = self._dialog()
        dialog.resize(580, 390)
        dialog.show()
        for name, index in dialog._page_rows.items():
            dialog._navigation.setCurrentRow(index)
            QApplication.processEvents()
            page = dialog._pages.currentWidget()
            if isinstance(page, QScrollArea):
                self.assertEqual(page.horizontalScrollBar().maximum(), 0, name)
        dialog._clean_check.toggle()
        dialog.reject()
        reopened = self._dialog()
        self.assertEqual(reopened.size(), dialog.size())
        self.assertNotEqual(reopened._clean_check.isChecked(), dialog._clean_check.isChecked())

    def test_sidebar_matches_framenote_row_geometry(self) -> None:
        dialog = self._dialog()
        dialog.show()
        QApplication.processEvents()
        nav = dialog._navigation
        viewport = nav.viewport()
        self.assertEqual(nav.iconSize(), QSize(17, 17))
        self.assertEqual(viewport.mapTo(nav, QPoint()), QPoint(6, 5))
        rows = [nav.visualItemRect(nav.item(i)) for i in range(nav.count())]
        self.assertEqual([(row.y(), row.height()) for row in rows], [(41 * i, 41) for i in range(nav.count())])

        QTest.mouseClick(viewport, Qt.MouseButton.LeftButton, pos=rows[0].center())
        image = viewport.grab().toImage()
        ratio = image.devicePixelRatio()
        x = round((rows[0].right() - 14) * ratio)
        selected = QColor(self.theme.palette().selection_solid if self.theme.effective_mode == "light"
                          else self.theme.palette().divider)
        tile = [y for y in range(rows[0].height()) if image.pixelColor(x, round(y * ratio)) == selected]
        self.assertEqual(tile, list(range(2, 39)))

    def test_sidebar_selects_the_matching_settings_page(self) -> None:
        dialog = self._dialog()
        dialog.show()
        QApplication.processEvents()
        nav = dialog._navigation
        self.assertLess(nav.geometry().right(), dialog._panel.geometry().left())
        self.assertEqual(nav.count(), dialog._pages.count())
        self.assertEqual(nav.currentRow(), 0)
        self.assertIs(dialog.focusWidget(), nav)
        QTest.mouseClick(
            nav.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ControlModifier,
            pos=nav.visualItemRect(nav.item(0)).center(),
        )
        self.assertTrue(nav.item(0).isSelected())
        sections = [
            ("系统集成", dialog._wrap_flat_check), ("临时目录", dialog._temp_edit),
            ("常规", dialog._language_combo), ("预览", dialog._text_spin),
            ("密码", dialog._remember_check),
            ("快捷键", dialog.shortcut_page.search), ("使用说明", dialog.guide_page.hints[0][0]),
            ("更新", dialog.updates_page.check), ("问题反馈", dialog.feedback_page.issues),
            ("关于", dialog.about_page.home),
        ]
        self.assertEqual(nav.count(), len(sections))
        for row, (label, control) in enumerate(sections):
            with self.subTest(section=label):
                item = nav.item(row)
                self.assertEqual(item.text(), label)
                self.assertFalse(item.icon().isNull())
                QTest.mouseClick(nav.viewport(), Qt.MouseButton.LeftButton, pos=nav.visualItemRect(item).center())
                self.assertTrue(item.isSelected())
                self.assertTrue(dialog._pages.currentWidget().isAncestorOf(control))
                self.assertTrue(control.isVisible())

    def test_shortcut_edits_are_staged_searchable_and_checked_for_conflicts(self):
        dialog = self._dialog()
        dialog.show()
        self.addCleanup(dialog.close)
        dialog._navigation.setCurrentRow(dialog._page_rows["shortcuts"])
        QApplication.processEvents()
        page = dialog.shortcut_page
        page.search.setText("新建标签")
        self.assertTrue(page.rows["new_tab"].isVisible())
        self.assertFalse(page.rows["export"].isVisible())
        QTest.mouseClick(page.rows["new_tab"], Qt.MouseButton.LeftButton)
        editor = page.editor
        QTest.keyClick(editor.field, Qt.Key.Key_E, Qt.KeyboardModifier.ControlModifier)
        self.assertFalse(editor.confirm.isEnabled())
        self.assertIn("导出", editor.message.text())
        QTest.keyClick(editor.field, Qt.Key.Key_J, Qt.KeyboardModifier.ControlModifier)
        editor.confirm.click()
        self.assertEqual(page.bindings["new_tab"], ("Ctrl+J",))
        self.assertIs(dialog.focusWidget(), page.rows["new_tab"])
        self.assertFalse(self.settings.contains(KEY_SHORTCUTS))
        page.by_key.setChecked(True)
        QTest.keyClick(page.search, Qt.Key.Key_J, Qt.KeyboardModifier.ControlModifier)
        self.assertTrue(page.rows["new_tab"].isVisible())
        self.assertFalse(page.rows["add"].isVisible())
        QTest.keyClick(page.search, Qt.Key.Key_F10)
        self.assertTrue(page.empty.isVisible())
        dialog.reject()
        self.assertFalse(self.settings.contains(KEY_SHORTCUTS))

    def test_saved_keys_drive_guide_and_reset_with_other_preferences(self):
        dialog = self._dialog()
        page = dialog.shortcut_page
        page.bindings["export"] = ("Ctrl+Alt+J",)
        page.edited.emit()
        self.assertIn("Ctrl+Alt+J", dialog.guide_page.hints[-1][0].text())
        dialog.updates_page.auto.setChecked(False)
        self.assertFalse(self.settings.contains(KEY_UPDATE_AUTO))
        dialog.apply()
        reopened = self._dialog()
        self.assertEqual(reopened.shortcut_page.bindings["export"], ("Ctrl+Alt+J",))
        self.assertFalse(reopened.updates_page.auto.isChecked())
        reopened.shortcut_page.reset()
        self.assertEqual(reopened.shortcut_page.bindings["export"], ("Ctrl+E",))
        self.assertIn("Ctrl+E", reopened.guide_page.hints[-1][0].text())

    def test_update_source_is_staged_and_saved(self):
        from zipmerge.util.settings import KEY_UPDATE_SOURCE
        dialog = self._dialog()
        combo = dialog.updates_page.source
        self.assertEqual(combo.currentData(), "auto")
        combo.setCurrentIndex(combo.findData("github"))
        self.assertFalse(self.settings.contains(KEY_UPDATE_SOURCE))
        dialog.apply()
        self.assertEqual(self._dialog().updates_page.source.currentData(), "github")

    def test_feedback_and_home_open_the_correct_destinations(self):
        from zipmerge.core.updates import HOMEPAGE
        from zipmerge.ui import settings_info
        dialog = self._dialog()
        feedback = dialog.feedback_page
        feedback.directory = self.tmp / "logs"
        with mock.patch.object(settings_info.QDesktopServices, "openUrl", return_value=True) as open_url:
            feedback.issues.click()
            self.assertEqual(open_url.call_args.args[0].toString(), HOMEPAGE + "/issues/new/choose")
            feedback.contact.click()
            self.assertEqual(open_url.call_args.args[0].toString(), "https://www.meidios.cc/#contact")
            self.assertFalse(feedback.directory.exists())
            feedback.open_log.click()
            self.assertEqual(Path(open_url.call_args.args[0].toLocalFile()), feedback.directory)
            feedback.save_log.click()
            report, = feedback.directory.glob("*.json")
            self.assertEqual(json.loads(report.read_text("utf-8"))["app"], "ZipMerge")
            dialog.about_page.home.click()
            self.assertEqual(open_url.call_args.args[0].toString(), HOMEPAGE)
            dialog.about_page.website.click()
            self.assertEqual(open_url.call_args.args[0].toString(), "https://www.meidios.cc/")
            open_url.return_value = False
            feedback.issues.click()
            self.assertIn("GitHub", feedback.message.text())
            for page, button in ((feedback, feedback.contact), (dialog.about_page, dialog.about_page.website)):
                open_url.return_value = False
                button.click()
                self.assertIn("MEIDIOS", page.message.text())
                open_url.return_value = True
                button.click()
                self.assertEqual(page.message.text(), "")

    def test_sidebar_keeps_edits_and_scroll_position_until_cancel(self) -> None:
        dialog = self._dialog()
        dialog.resize(dialog.width(), 400)
        dialog.show()
        QApplication.processEvents()
        nav = dialog._navigation
        before = dialog._wrap_flat_check.isChecked()
        dialog._wrap_flat_check.setChecked(not before)
        scroll = dialog._pages.currentWidget().verticalScrollBar()
        self.assertGreater(scroll.maximum(), 0)
        scroll.setValue(scroll.maximum())
        position = scroll.value()
        nav.setFocus()
        QTest.keyClick(nav, Qt.Key.Key_Down)
        self.assertEqual(dialog._pages.currentIndex(), 1)
        QTest.keyClick(nav, Qt.Key.Key_Up)
        self.assertEqual(dialog._pages.currentIndex(), 0)
        self.assertEqual(scroll.value(), position)
        self.assertEqual(dialog._wrap_flat_check.isChecked(), not before)
        buttons = dialog.findChild(QDialogButtonBox)
        self.assertGreater(buttons.geometry().top(), dialog._pages.geometry().bottom())
        buttons.button(QDialogButtonBox.StandardButton.Cancel).click()
        self.assertFalse(self.settings.contains(KEY_EXTRACT_HERE_WRAP_FLAT))

    def test_flat_archive_preference_is_on_by_default_and_persisted_on_apply(self):
        dialog = self._dialog()
        self.assertTrue(dialog._wrap_flat_check.isChecked())
        dialog._wrap_flat_check.setChecked(False)
        self.assertFalse(self.settings.contains(KEY_EXTRACT_HERE_WRAP_FLAT))
        dialog.apply()
        self.assertFalse(self._dialog()._wrap_flat_check.isChecked())

    def test_format_checks_cover_builtin_and_custom(self) -> None:
        self.integration.set_custom_suffixes([".psarc"])
        dialog = self._dialog()

        expected = set(ARCHIVE_SUFFIXES) | {".psarc"}
        self.assertEqual(set(dialog._checks), expected)
        self.assertEqual(dialog._candidate_extensions(), sorted(expected))
        self.assertEqual(dialog._checked_exts(), set())

    def test_state_mirrors_existing_registration(self) -> None:
        self.integration.register([".zip"], add_to_session=False, open_with=True)
        dialog = self._dialog()

        self.assertEqual(dialog._checked_exts(), {".zip"})
        self.assertFalse(dialog._add_session_check.isChecked())
        self.assertTrue(dialog._open_with_check.isChecked())
        self.assertTrue(dialog._extract_here_check.isChecked())
        self.assertIn("已关联 .zip", dialog._status_label.text())
        self.assertIn("已关闭", dialog._status_label.text())

    def test_status_text_when_unregistered(self) -> None:
        dialog = self._dialog()
        self.assertEqual(dialog._status_label.text(), "当前尚未注册系统集成。")

    def test_settings_columns_and_theme_preview_cancel(self):
        self.theme.set_mode("dark")
        dialog = self._dialog()
        dialog.resize(820, 700)
        dialog._navigation.setCurrentRow(dialog._page_rows["general"])
        dialog.show()
        QApplication.processEvents()
        nav, panel = dialog._navigation, dialog._panel
        self.assertEqual((nav.x(), nav.width(), panel.x(), panel.width()), (12, 160, 182, 626))
        self.assertEqual((nav.y(), nav.height()), (panel.y(), panel.height()))
        self.assertEqual(dialog._pages.mapTo(dialog, QPoint()).x(), 195)
        self.assertEqual(dialog._save.mapTo(dialog, dialog._save.rect().bottomRight()), QPoint(794, 675))
        modes = dialog._modes
        self.assertEqual(len({b.width() for b in modes.buttons()}), 1)
        QTest.mouseClick(modes.button(1), Qt.MouseButton.LeftButton)
        self.assertEqual(self.theme.palette().chrome, "#DAD7D2")
        self.assertEqual(dialog._save.property("variant"), "primary")
        self.assertEqual(self.theme.mode_preference, "dark")
        dialog.reject()
        self.assertEqual(self.theme.palette().chrome, "#1B1B1D")
        self.assertFalse(self.settings.contains(KEY_THEME_MODE))

    def test_general_page_ignores_retired_appearance_preferences(self):
        from PySide6.QtWidgets import QComboBox, QLabel

        self.settings.set_value(KEY_THEME_MODE, "dark")
        self.settings.set_value("appearance/accent", "#2FA6E6")
        self.settings.set_value("appearance/density", "compact")
        self.theme.restore(self.settings)
        dialog = self._dialog()
        page = dialog._pages.widget(dialog._page_rows["general"])
        labels = {label.text() for label in page.findChildren(QLabel)}
        self.assertFalse(labels.intersection({"强调色", "界面密度"}))
        self.assertFalse(any(combo.findData("compact") >= 0 for combo in page.findChildren(QComboBox)))
        self.assertEqual(self.theme.palette().accent, "#A8DDFD")
        self.assertEqual(self.theme.metrics().nav_tile_padding_y, 10)
        dialog._modes.button(1).click()
        self.assertEqual(self.theme.effective_mode, "light")
        self.assertEqual(self.settings.value(KEY_THEME_MODE), "dark")
        dialog._font_spin.setValue(150)
        dialog.apply()
        self.assertEqual(self.theme.palette().mode, "light")
        self.assertEqual(self.theme.palette().accent, "#1C6096")
        self.assertEqual(self.settings.value(KEY_THEME_MODE), "light")
        self.assertEqual(self.theme.metrics().font_body, 21)
        self.assertEqual(self.theme.metrics().nav_tile_padding_y, 10)
        self.assertEqual(self.settings.value("appearance/accent"), "#2FA6E6")
        self.assertEqual(self.settings.value("appearance/density"), "compact")

    # ---- 落盘 -------------------------------------------------------
    def test_apply_registers_checked_and_persists_settings(self) -> None:
        dialog = self._dialog()
        dialog._checks[".zip"].setChecked(True)
        dialog._checks[".7z"].setChecked(True)
        dialog._add_session_check.setChecked(True)
        dialog._open_with_check.setChecked(False)

        self._set_combo(dialog._layout_combo, "bottom")
        self._set_combo(dialog._format_combo, "7z")
        dialog._font_spin.setValue(120)
        dialog._text_spin.setValue(8)
        dialog._video_limit_spin.setValue(768)
        dialog._output_edit.setText(str(self.tmp / "out"))
        dialog._clean_check.setChecked(False)
        dialog.apply()

        self.assertEqual(self.integration.registered_extensions(), {".7z", ".zip"})
        self.assertTrue(registry.key_exists(self.root, si.add_to_session_key(self.prefix)))
        self.assertFalse(
            registry.key_exists(self.root, si.open_with_shell_key(".zip", self.prefix))
        )
        self.assertEqual(self.settings.value(KEY_FONT_SCALE, 0, int), 120)
        self.assertFalse(self.settings.contains("appearance/density"))
        self.assertFalse(self.settings.contains("appearance/accent"))
        self.assertEqual(self.settings.value(KEY_LAYOUT), "bottom")
        self.assertEqual(self.settings.value(KEY_OUTPUT_FORMAT), "7z")
        self.assertEqual(self.settings.value(KEY_OUTPUT_DIR), str(self.tmp / "out"))
        self.assertEqual(self.settings.value(KEY_PREVIEW_TEXT_LIMIT, 0, int), 8 * 1024 * 1024)
        self.assertEqual(
            self.settings.value(KEY_PREVIEW_VIDEO_AUTO_LIMIT, 0, int),
            768 * 1024 * 1024,
        )
        self.assertFalse(self.settings.value(KEY_TEMP_CLEAN_ON_CLOSE, True, bool))
        self.assertEqual(self.theme.font_scale, 120)
        self.assertEqual(self.theme.metrics().control_height, 32)

    def test_apply_unregisters_unchecked_extension(self) -> None:
        self.integration.register([".zip", ".7z"])
        dialog = self._dialog()
        self.assertEqual(dialog._checked_exts(), {".7z", ".zip"})

        dialog._checks[".7z"].setChecked(False)
        dialog.apply()

        self.assertEqual(self.integration.registered_extensions(), {".zip"})
        self.assertIsNone(
            registry.read_value(self.root, si.open_with_progids_key(".7z", self.prefix), PROGID)
        )
        self.assertTrue(
            registry.key_exists(self.root, si.open_with_shell_key(".7z", self.prefix))
        )

    # ---- 自定义后缀 -------------------------------------------------
    def test_custom_suffix_add_validates_and_removes(self) -> None:
        dialog = self._dialog()

        with mock.patch.object(sd.QMessageBox, "warning") as warning:
            dialog._custom_edit.setText("??")
            dialog._add_custom()
            warning.assert_called_once()
        self.assertEqual(dialog._custom_exts, [])

        dialog._custom_edit.setText("PSARC")
        dialog._add_custom()
        self.assertEqual(dialog._custom_exts, [".psarc"])
        self.assertEqual(dialog._custom_list.count(), 1)
        self.assertIn(".psarc", dialog._checks)

        dialog._custom_edit.setText(".zip")
        dialog._add_custom()
        self.assertEqual(dialog._custom_exts, [".psarc"])
        self.assertIn("内置格式", dialog._status_label.text())

        dialog._custom_list.setCurrentRow(0)
        dialog._remove_custom()
        self.assertEqual(dialog._custom_exts, [])
        self.assertEqual(dialog._custom_list.count(), 0)
        self.assertNotIn(".psarc", dialog._checks)

    def test_removed_custom_suffix_is_unregistered_on_apply(self) -> None:
        self.integration.set_custom_suffixes([".psarc"])
        self.integration.register([".psarc"])
        dialog = self._dialog()
        self.assertEqual(dialog._custom_exts, [".psarc"])

        dialog._custom_list.setCurrentRow(0)
        dialog._remove_custom()
        dialog.apply()

        self.assertEqual(self.integration.custom_suffixes(), [])
        self.assertFalse(
            registry.has_value(
                self.root, si.open_with_progids_key(".psarc", self.prefix), PROGID
            )
        )
        self.assertEqual(self.integration.registered_extensions(), set())

    # ---- 一键撤销 ---------------------------------------------------
    def test_unregister_all_button_clears_registry(self) -> None:
        self.integration.register([".zip", ".7z"], add_to_session=True, open_with=True)
        dialog = self._dialog()

        with mock.patch.object(
            sd.QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes
        ):
            dialog._unregister_all()

        status = self.integration.status()
        self.assertFalse(status.registered)
        self.assertEqual(status.extensions, ())
        self.assertEqual(dialog._checked_exts(), set())
        self.assertFalse(dialog._add_session_check.isChecked())
        self.assertFalse(dialog._open_with_check.isChecked())

    # ---- 临时目录 ---------------------------------------------------
    def test_clear_failure_is_reported_and_session_is_retained(self):
        from zipmerge.util.tempdir import create_session_dir
        old = create_session_dir(self.tmp)
        dialog = self._dialog()
        with mock.patch.object(sd.QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes), \
             mock.patch("zipmerge.util.tempdir.shutil.rmtree", side_effect=PermissionError), \
             mock.patch.object(sd.QMessageBox, "warning") as warning:
            dialog._clear_temp()
        self.assertIn("1 个会话目录未清理", warning.call_args.args[2])
        self.assertTrue(old.is_dir())

    def test_temp_page_reports_usage_and_clears(self) -> None:
        from zipmerge.util.tempdir import create_session_dir, session_root
        old = create_session_dir(self.tmp)
        (old / "blob.bin").write_bytes(b"x" * 4096)
        foreign = session_root(self.tmp) / "session-a"
        foreign.mkdir()
        keep = foreign / "素材.wav"
        keep.write_bytes(b"original")
        dialog = self._dialog()
        self.assertIn("4.0 KB", dialog._usage_label.text())
        with mock.patch.object(sd.QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes) as ask:
            with mock.patch.object(sd.QFileDialog, "getExistingDirectory", return_value=str(foreign)):
                dialog._prompt_temp_root()
            dialog._clear_temp()
            ask.assert_not_called()
            self.assertFalse(dialog._clear_button.isEnabled())
            dialog._temp_edit.setText(str(self.tmp))
            dialog._clear_temp()
            self.assertIn(str(session_root(self.tmp)), ask.call_args.args[2])
        self.assertEqual(keep.read_bytes(), b"original")
        self.assertFalse(old.exists())
        self.assertIn("0 B", dialog._usage_label.text())


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
