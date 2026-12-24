import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QItemSelectionModel, QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from zipmerge.engine import create_archive
from zipmerge.ui.main_window import MainWindow
from zipmerge.util.settings import KEY_TEMP_ROOT, Settings


class TreeShortcutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.d = Path(temp.name)
        settings = Settings("ZipMergeTest", "TreeClipboard")
        settings._store = QSettings(str(self.d/"prefs.ini"), QSettings.Format.IniFormat)
        settings.set_value(KEY_TEMP_ROOT, str(self.d/"sessions"))
        self.w = MainWindow(settings)
        self.addCleanup(self.w.deleteLater)
        self.addCleanup(self.w.close)
        self.addCleanup(setattr, self.w, "_close_choice", lambda pending: "discard")
        self.addCleanup(self.app.clipboard().clear)
        self.w.show()
        self.tab = self.w.current_tab()
        self.p = self.tab.target_panel
        src = self.d/"输入"
        (src/"对白"/"子目录").mkdir(parents=True)
        (src/"对白"/"子目录"/"深层.txt").write_bytes(b"nested")
        (src/"对白"/"音频.wav").write_bytes(b"sound")
        (src/"其他.txt").write_bytes(b"other")
        self.archive = self.d/"源包.zip"
        create_archive(self.archive, "zip", src)
        self.wrapper = self.tab.session.import_archive(self.archive)
        self.tab.source_panel.refresh()
        self.folder = next(n for n in self.wrapper.children if n.is_dir)
        self.file = next(n for n in self.folder.children if not n.is_dir)
        self.app.processEvents()
        self.p.view.expandAll()
        self.p.view.setFocus()
        self.w.activateWindow()
        self.app.processEvents()

    def select(self, node):
        self.p.view.setCurrentIndex(self.p.model.index_for_node(node))

    def chord(self, key, view=None):
        QTest.keyClick(view or self.p.view, key, Qt.KeyboardModifier.ControlModifier)
        QTest.keyRelease(view or self.p.view, Qt.Key.Key_Control)

    def test_scope_including_collapsed_descendants_and_reset(self):
        self.select(self.file)
        self.p.view.collapse(self.p.model.index_for_node(self.folder.children[0]))
        self.chord(Qt.Key.Key_A)
        self.assertEqual(set(self.p.selected_nodes()), set(self.folder.children))
        self.app.processEvents()
        self.assertEqual(self.p._selection_stats.text(), "已选 2 项")
        self.chord(Qt.Key.Key_A)
        self.assertEqual(set(self.p.selected_nodes()), set(self.wrapper.walk()))
        self.app.processEvents()
        self.assertEqual(self.p._selection_stats.text(), f"已选 {len(list(self.wrapper.walk()))} 项")
        self.select(self.folder)
        self.chord(Qt.Key.Key_A)
        self.assertEqual(set(self.p.selected_nodes()), set(self.folder.children))

    def test_selection_count_includes_descendants_and_updates_after_reload(self):
        selection = self.p.view.selectionModel()
        other = next(n for n in self.wrapper.children if not n.is_dir)
        nested = self.folder.children[0].children[0]
        self.assertEqual(self.p._selection_stats.text(), "已选 0 项")
        totals = self.p._stats.text()

        self.select(self.folder)
        self.app.processEvents()
        self.assertEqual(self.p._selection_stats.text(), "已选 1 项")

        flags = QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows
        for node in (self.file, nested, other):
            selection.select(self.p.model.index_for_node(node), flags)
        self.app.processEvents()
        self.assertEqual(self.p._selection_stats.text(), "已选 4 项")
        self.assertEqual(self.p._stats.text(), totals)

        self.p.reload_now()
        self.app.processEvents()
        self.assertEqual(self.p._selection_stats.text(), "已选 4 项")

        self.tab.session.delete([other])
        self.app.processEvents()  # Apply the scheduled model reset.
        self.app.processEvents()
        self.assertEqual(self.p._selection_stats.text(), "已选 3 项")

        selection.clearSelection()
        self.app.processEvents()
        self.assertEqual(self.p._selection_stats.text(), "已选 0 项")

    def test_copy_external_and_internal_and_failed_replacement(self):
        with patch("zipmerge.ui.drag_export.QStandardPaths.writableLocation", return_value=str(self.d/"cache")):
            self.select(self.folder)
            self.chord(Qt.Key.Key_C)
            urls = self.app.clipboard().mimeData().urls()
            self.assertEqual(len(urls), 1)
            path = Path(urls[0].toLocalFile())
            self.assertEqual((path/"音频.wav").read_bytes(), b"sound")
            self.assertEqual((path/"子目录"/"深层.txt").read_bytes(), b"nested")
            with patch.object(self.p._drag_export, "_run", return_value=None):
                self.select(self.file)
                self.chord(Qt.Key.Key_C)
                self.assertEqual(self.app.clipboard().mimeData().urls(), urls)
            dest = self.tab.session.new_folder(self.tab.session.root, "放这里")
            self.app.processEvents()
            self.select(dest)
            self.chord(Qt.Key.Key_V)
            self.assertEqual([n.name for n in dest.children], ["对白"])
            self.assertIsNot(dest.children[0], self.folder)
            with patch.object(self.w, "_close_choice", return_value="discard"):
                self.w._close_tab(0)
            self.assertTrue(path.is_dir())

    def test_copy_folder_with_repeated_member(self):
        self.tab.session.paste([self.file], self.wrapper)
        self.app.processEvents()
        with patch("zipmerge.ui.drag_export.QStandardPaths.writableLocation", return_value=str(self.d/"cache")):
            self.select(self.wrapper)
            self.chord(Qt.Key.Key_C)
            path = Path(self.app.clipboard().mimeData().urls()[0].toLocalFile())
            self.assertEqual((path/self.file.name).read_bytes(), (path/"对白"/self.file.name).read_bytes())

    def test_flat_source_list_copies_original_archive(self):
        panel = self.tab.source_panel
        panel.view.setFocus()
        self.chord(Qt.Key.Key_A, panel.view)
        self.chord(Qt.Key.Key_C, panel.view)
        urls = self.app.clipboard().mimeData().urls()
        self.assertEqual(len(urls), 1)
        self.assertTrue(Path(urls[0].toLocalFile()).samefile(self.archive))
