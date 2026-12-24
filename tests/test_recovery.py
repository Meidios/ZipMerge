import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QMessageBox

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
