import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEventLoop, QSettings, QStandardPaths, QTimer
from PySide6.QtWidgets import QApplication, QDialogButtonBox, QMessageBox

from zipmerge.core.recovery import capture, decode, encode
from zipmerge.engine import create_archive
from zipmerge.ui.main_window import MainWindow
from zipmerge.util.settings import KEY_TEMP_ROOT, Settings


class RecoveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name)
        settings = Settings("ZipMergeTest", "Recovery")
        settings._store = QSettings(str(self.path / "prefs.ini"), QSettings.Format.IniFormat)
        settings.set_value(KEY_TEMP_ROOT, str(self.path / "temp"))
        self.window = MainWindow(settings, recovery=True, recovery_dir=self.path / "records")
        self.window._close_choice = lambda tabs: "discard"
        self.addCleanup(self.window.deleteLater)
        self.addCleanup(self.window.close)
        self.window.show()
        self.manager = self.window.recovery
        self.store = self.manager.store
        self.tab = self.window.current_tab()
        self.session = self.tab.session
        self.key = self.tab.recovery_key
        self.session.new_folder(self.session.root, "交付")
        self.tab.export_bar._project_edit.setText("音频项目")

    def flush(self):
        self.manager.writer.submit(lambda: None).result(timeout=5)
        self.app.processEvents()

    def _wait(self, predicate):
        loop = QEventLoop()
        timer = QTimer(loop)
        timer.timeout.connect(lambda: loop.quit() if predicate() else None)
        timer.start(15)
        QTimer.singleShot(5000, loop, loop.quit)
        if not predicate():
            loop.exec()
        self.assertTrue(predicate(), self.window.updates.status)

    def _update(self, *, cached=True):
        from tests.test_updates import parse, metadata, policy, BODY
        from zipmerge.ui import update_checker
        self.enterContext(patch.object(QStandardPaths, "writableLocation", return_value=str(self.path)))
        self.enterContext(patch.object(update_checker, "__version__", "0.1.10"))
        u = self.window.updates
        u.release = parse(metadata())
        u.policy = policy()
        job = Mock()
        job.alive.return_value = True
        self.enterContext(patch.object(update_checker, "prepare", return_value=job))
        if cached:
            u.cache_path.parent.mkdir(parents=True, exist_ok=True)
            u.cache_path.write_bytes(BODY)
            u._transition("ready", "")
            self.window.restart.request()
        else:
            def fetch(url, limit, consume, done, *, asset):
                self.assertTrue(asset)
                consume(BODY)
                done("", False)
            self.enterContext(patch.object(u, "_get", side_effect=fetch))
            u._transition("available", "")
            def confirm():
                box = self.app.activeModalWidget()
                buttons = box.findChild(QDialogButtonBox).buttons()
                next(b for b in buttons if b.text() == "立即更新").click()
            QTimer.singleShot(0, confirm)
            self.window.update_button.click()
        return job

    def test_one_click_restores_multiple_workspaces_and_drafts(self):
        other = self.window.new_tab()
        other.session.new_folder(other.session.root, "另一个会话")
        self.window._tabs.setCurrentWidget(self.tab)
        stages = []
        u = self.window.updates
        u.state_changed.connect(lambda: stages.append(u.state))
        with patch.object(self.window, "_close_choice", side_effect=AssertionError):
            ticket = self._update(cached=False)
            self._wait(lambda: ticket.finish.called)
        ticket.finish.assert_called_once_with(True)
        self.assertTrue(u.closed)
        self.assertFalse(self.window.isVisible())
        for state in ("downloading", "verifying", "saving", "stopping", "restarting"):
            self.assertIn(state, stages)
        self.assertEqual(len(self.store.keys()), 2)
        restored = MainWindow(self.window.settings, recovery=True, recovery_dir=self.store.folder)
        restored._close_choice = lambda tabs: "discard"
        self.addCleanup(restored.deleteLater)
        self.addCleanup(restored.close)
        restored.recovery.offer()
        self.assertEqual([tab.session.root.children[0].name for tab in restored._workspaces()],
                         ["交付", "另一个会话"])
        self.assertEqual(restored.current_tab().export_bar._project_edit.text(), "音频项目")
        self.assertTrue(restored.current_tab().dirty)

    def test_update_save_error_cancels_before_stopping(self):
        with patch.object(self.store, "write", side_effect=OSError("full")):
            ticket = self._update()
            self._wait(lambda: ticket.finish.called)
        ticket.finish.assert_called_once_with(False)
        self.assertFalse(self.session._scan_cancel.is_set())
        self.assertTrue(self.window.isVisible())
        self.assertIn("full", self.window.updates.status)

    def test_update_stop_timeout_keeps_editing_and_ready_package(self):
        with patch.object(self.tab.preview_panel, "stopped", return_value=False):
            ticket = self._update()
            self._wait(lambda: self.window.updates.state == "stopping")
            self.assertTrue(self.session._scan_cancel.is_set())
            self.window.restart.deadline = 0
            self._wait(lambda: ticket.finish.called)
        ticket.finish.assert_called_once_with(False)
        self.assertTrue(self.window.isVisible())
        self.assertTrue(self.window.updates.cache_path.exists())
        self.assertFalse(self.session._scan_cancel.is_set())
        self.assertFalse(self.manager.suspended)
        self.assertIn("超时", self.window.updates.status)

    def test_update_cancels_foreground_and_inflight_scan_before_commit(self):
        from threading import Event
        from zipmerge.ui.export_runner import ProgressDialog
        from zipmerge.engine import ArchiveCancelled
        entered, stopped = Event(), Event()

        def slow_scan(path, directory, cancel):
            entered.set()
            if not cancel.wait(4):
                raise AssertionError("scan was not cancelled")
            stopped.set()
            raise ArchiveCancelled("stopped")

        directory = self.path / "大量待扫描的素材"
        directory.mkdir()
        with patch("zipmerge.core.file_state.scan_disk", side_effect=slow_scan):
            self.session.import_disk_paths([directory])
            self.assertTrue(entered.wait(2))
            task = ProgressDialog(self.window)
            cancelled = []
            task.cancel_requested.connect(lambda: (cancelled.append(True), task.accept()))
            task.show()
            self.app.processEvents()
            ticket = self._update()
            self._wait(lambda: ticket.finish.called)
        self.assertTrue(stopped.is_set())
        self.assertEqual(cancelled, [True])
        ticket.finish.assert_called_once_with(True)

    def test_update_helper_exits_before_commit(self):
        ticket = self._update()
        ticket.alive.return_value = False
        self._wait(lambda: ticket.finish.called)
        ticket.finish.assert_called_once_with(False)
        self.assertTrue(self.window.isVisible())
        self.assertFalse(self.manager.closed)

    def test_update_commit_pipe_failure_keeps_window_usable(self):
        ticket = self._update()
        ticket.finish.return_value = False
        self._wait(lambda: self.window.updates.state == "blocked")
        self.assertTrue(self.window.isVisible())
        self.assertFalse(self.manager.closed)
        self.session.new_folder(self.session.root, "继续编辑")
        self.assertTrue(self.tab.dirty)

    def test_update_cancel_never_commits(self):
        ticket = self._update()
        self._wait(lambda: self.window.restart.dialog is not None)
        self.window.restart.dialog.request_cancel()
        ticket.finish.assert_called_once_with(False)
        self.assertTrue(self.window.isVisible())
        self.assertTrue(self.tab.dirty)

    def test_snapshots_are_ordered_and_discarded_on_close(self):
        self.assertTrue(all(t.isActive() for t in self.tab.recovery_timers))
        self.manager.save(self.tab)
        self.session.new_folder(self.session.root, "第二版")
        self.manager.save(self.tab)
        self.flush()
        self.assertEqual(len(self.store.load(self.key)["nodes"]), 2)
        current, previous = self.store.paths(self.key)
        self.assertTrue(previous.exists())
        current.write_bytes(b"partial")
        self.assertEqual(len(self.store.load(self.key)["nodes"]), 1)
        self.window.close()
        self.assertFalse(self.store.keys())

    def test_encrypted_archive_and_repeated_references(self):
        src = self.path / "src"
        src.mkdir()
        (src / "对白.txt").write_bytes(b"abc")
        archive = self.path / "压缩包.7z"
        create_archive(archive, "7z", src, password="fixture-only")
        wrapper = self.session.import_archive(archive, password="fixture-only")
        self.session.paste([wrapper.children[0]], self.session.root.children[0])
        self.tab.export_bar._output_password = "fixture-output"
        self.manager.save(self.tab)
        self.flush()
        payload = self.store.paths(self.key)[0].read_bytes()
        self.assertNotIn(b"fixture-", payload)
        with patch("zipmerge.ui.archive_loader.QInputDialog.getText", return_value=("fixture-only", True)):
            restored = self.manager.restore("a" * 32, decode(payload))
        self.assertTrue(restored.dirty)
        self.assertEqual(restored.session.root.total_file_count(), 2)
        self.assertEqual(restored.export_bar._project_edit.text(), "音频项目")
        self.assertTrue(restored.export_bar._needs_password)
        with patch("zipmerge.ui.export_bar.QInputDialog.getText", return_value=("", False)), \
                patch.object(restored.export_bar, "build_options") as options:
            restored.export_bar.request_temporary_export()
            self.assertTrue(restored.export_bar._needs_password)
            options.assert_not_called()

    def test_missing_file_can_be_relocated_and_reconfirmed(self):
        original = self.path / "旧.txt"
        original.write_text("old")
        self.session.import_disk_paths([original])
        payload = encode(capture(self.session, {}, False))
        moved = original.rename(self.path / "新.txt")
        with patch("zipmerge.ui.recovery.QFileDialog.getOpenFileName", return_value=(str(moved), "")), \
                patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            restored = self.manager.restore("a" * 32, decode(payload))
        node = restored.session.root.children[-1]
        self.assertEqual(node.name, "旧.txt")
        self.assertEqual(node.source.disk_path, str(moved))

    def test_invalid_paths_and_future_version_are_rejected(self):
        record = capture(self.session, {}, False)
        for name in ("..", "x/y", "D:escape"):
            record["nodes"][0][1] = name
            with self.assertRaises(ValueError):
                decode(json.dumps(record))
        record["version"] = 999
        with self.assertRaises(ValueError):
            decode(json.dumps(record))

    def test_recovery_requires_confirmation_for_unfinished_import(self):
        from concurrent.futures import Future

        folder = self.path / "待扫描"
        folder.mkdir()
        with patch("zipmerge.core.imports.start_scan", return_value=Future()):
            self.session.import_disk_paths([folder])
        self.manager.save(self.tab)
        self.flush()
        record = self.store.load(self.key)
        self.assertIsNone(record["disk"][str(folder)])
        with patch.object(self.manager, "_confirm", return_value=False) as confirm:
            self.assertIsNone(self.manager.restore(self.key, record))
        confirm.assert_called_once_with(folder)
        self.assertEqual(self.store.keys(), [self.key])

    def test_invalid_export_settings_fall_back_to_previous_snapshot(self):
        self.tab.export_bar._settings.values["unrelated"] = "private"
        self.manager.save(self.tab)
        self.manager.save(self.tab)
        self.flush()
        record = self.store.load(self.key)
        self.assertNotIn("unrelated", record["draft"])
        record["draft"]["export/level"] = "bad"
        self.store.paths(self.key)[0].write_text(json.dumps(record))
        self.assertIsInstance(self.store.load(self.key)["draft"]["export/level"], int)

    def test_cancel_close_keeps_each_tab(self):
        second = self.window.new_tab()
        second.session.new_folder(second.session.root, "second")
        for tab in self.window._workspaces():
            self.manager.save(tab)
        self.flush()
        with patch.object(self.window, "_close_choice", return_value="cancel"):
            self.assertFalse(self.window.close())
        self.assertEqual(len(self.store.keys()), 2)
        self.window._close_tab(1)
        self.flush()
        self.assertEqual(self.store.keys(), [self.key])
