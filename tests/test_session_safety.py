import tempfile
import unittest
from pathlib import Path

from zipmerge.core.session import MergeSession
from zipmerge.util.tempdir import create_session_dir, purge_stale, session_root


class SessionSafetyTests(unittest.TestCase):
    def test_startup_only_purges_owned_and_inactive_sessions(self):
        with tempfile.TemporaryDirectory() as base:
            root = Path(base)
            active = create_session_dir(root)
            stale = create_session_dir(root)
            for parent in (root, session_root(root)):
                (parent / "session-music").mkdir()
            self.assertEqual(purge_stale(root, {active}), 1)
            self.assertFalse(stale.exists())
            self.assertTrue(active.exists())
            for parent in (root, session_root(root)):
                self.assertTrue((parent / "session-music").exists())

    def test_revision_survives_history_limit_and_distinguishes_branches(self):
        with tempfile.TemporaryDirectory() as base:
            sess = MergeSession(temp_root=Path(base), undo_limit=2)
            for name in "ABC":
                sess.new_folder(sess.root, name)
            saved = sess.undo.revision
            sess.undo.undo()
            sess.undo.redo()
            self.assertIs(sess.undo.revision, saved)
            sess.undo.undo()
            sess.new_folder(sess.root, "D")
            self.assertIsNot(sess.undo.revision, saved)

    def test_summary_cache_tracks_rename_move_delete_and_undo(self):
        from zipmerge.engine.sevenzip import ArchiveListing, ArchiveEntry
        with tempfile.TemporaryDirectory() as base:
            sess = MergeSession(temp_root=Path(base))
            wrap = sess.mount_archive(Path(base) / "组.zip", ArchiveListing([ArchiveEntry("文件.wav", 123)]))
            file = wrap.children[0]
            summary = sess.root.summary()
            self.assertEqual((summary.files, summary.dirs, summary.archive_bytes), (1, 1, 123))
            sess.rename(file, "修改.wav")
            self.assertIs(sess.root.summary(), summary)
            sess.move([file], sess.root, 0)
            self.assertEqual(wrap.summary().files, 0)
            self.assertEqual(sess.root.summary().archive_bytes, 123)
            sess.delete([file])
            self.assertEqual(sess.root.summary().files, 0)
            sess.undo.undo()
            sess.undo.undo()
            self.assertEqual(sess.root.summary(), summary)
            self.assertEqual(wrap.summary().files, 1)
