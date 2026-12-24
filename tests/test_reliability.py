import os
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from zipmerge.core.exporter import ExportCancelled, ExportFailure, ExportOptions, run_export
from zipmerge.core.file_state import SourceChanged
from zipmerge.core.preflight import apply_refresh, prepare_inputs, refresh_inputs
from zipmerge.core.session import MergeSession
from zipmerge.core.space import check_space
from zipmerge.core.verification import Member, read_member, verify_candidate
from zipmerge.engine import ArchiveError, create_archive, extract_entries


class ReliabilityTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.session = MergeSession(temp_root=self.root / "sessions")
        self.addCleanup(self.session.close)
        self.file = self.root / "输入" / "深层" / "音频.wav"
        self.file.parent.mkdir(parents=True)
        self.file.write_bytes(b"old")
        self.out = self.root / "交付.zip"
        self.out.write_bytes(b"original")
        self.opts = ExportOptions(self.out, stage_dir=self.session.stage_dir)

    def export(self, **kwargs):
        return run_export(self.session.root, self.session.sources, self.opts, **kwargs)

    def test_changed_file_requires_explicit_refresh(self):
        node, = self.session.import_disk_paths([self.file])
        self.session.rename(node, "保留.wav")
        self.file.write_bytes(b"new")
        os.utime(self.file, (1000000000, 1000000000))
        with self.assertRaises(ExportFailure):
            self.export()
        self.assertEqual(self.out.read_bytes(), b"original")
        apply_refresh(self.session, *refresh_inputs(self.session))
        self.export()
        extract_entries(self.out, None, self.root / "verify")
        self.assertEqual((self.root / "verify/保留.wav").read_bytes(), b"new")

    def test_refresh_invalidates_prior_export_even_after_undo(self):
        node, = self.session.import_disk_paths([self.file])
        previous = self.session.undo.revision
        self.session.rename(node, "另一版.wav")
        self.file.write_bytes(b"updated")
        apply_refresh(self.session, *refresh_inputs(self.session))
        self.session.undo.undo()
        self.assertIsNot(self.session.undo.revision, previous)
        self.export()

    def test_deep_addition_and_removal(self):
        node, = self.session.import_disk_paths([self.file.parent.parent])
        node.source.baseline.result()
        self.file.with_suffix(".txt").write_bytes(b"x")
        with self.assertRaises(SourceChanged):
            prepare_inputs(self.session.root, {})
        apply_refresh(self.session, *refresh_inputs(self.session))
        self.opts.prepared = prepare_inputs(self.session.root, {})
        self.file.unlink()
        with self.assertRaises(ExportFailure):
            self.export()
        self.assertEqual(self.out.read_bytes(), b"original")

    def test_archive_replaced_after_mount(self):
        archive = self.root / "替换.7z"
        create_archive(archive, "7z", self.file.parent)
        self.session.import_archive(archive)
        self.file.write_bytes(b"newer")
        temp = self.root / "new.7z"
        create_archive(temp, "7z", self.file.parent)
        temp.replace(archive)
        with self.assertRaises(ExportFailure):
            self.export()
        apply_refresh(self.session, *refresh_inputs(self.session))
        self.export()
        self.assertEqual(self.session.root.summary().archive_bytes, 5)

    def test_revision_changed_after_confirmation(self):
        self.session.import_disk_paths([self.file])
        self.opts.revision_valid = lambda: False
        with self.assertRaises(ExportFailure):
            self.export()

    def test_space_allocation_and_uncertain_estimates(self):
        warnings = []
        with mock.patch("zipmerge.core.space.shutil.disk_usage", return_value=SimpleNamespace(free=12)):
            check_space([(self.root, 6, 0), (self.root.parent, 6, 0)])
            with self.assertRaises(OSError):
                check_space([(self.root, 6, 0), (self.root.parent, 7, 0)])
            check_space([(self.root, 6, 7)], warnings.append)
        with mock.patch("zipmerge.core.space.shutil.disk_usage", side_effect=OSError):
            check_space([(self.root, 1, 2)], warnings.append)
        self.assertEqual(len(warnings), 2)

    def test_failed_verification_or_replacement_preserves_old_output(self):
        self.session.import_disk_paths([self.file])
        for name, error in (("verify_candidate", ArchiveError("bad archive")),
                            ("OutputState.commit", OSError("locked")),
                            ("copy_file", OSError(28, "disk full"))):
            progress = []
            with mock.patch("zipmerge.core.exporter." + name, side_effect=error):
                with self.assertRaises(ExportFailure):
                    self.export(on_progress=lambda pct, _: progress.append(pct))
            self.assertNotIn(100, progress)
            self.assertEqual(self.out.read_bytes(), b"original")
            self.assertFalse(list(self.root.glob(".*.tmp")))
        self.export()

    def test_cancel_or_mutate_during_verification(self):
        self.session.import_disk_paths([self.file])
        for phase in (92, 99, None):
            stop = threading.Event()
            def update(pct, _):
                if phase is None and pct == 99:
                    self.file.write_bytes(b"changed mid-export")
                elif pct == phase:
                    stop.set()
            with self.assertRaises(ExportFailure if phase is None else ExportCancelled):
                self.export(cancel=stop, on_progress=update)
            self.assertEqual(self.out.read_bytes(), b"original")

    def test_corrupt_missing_extra_empty_and_same_size_wrong_member(self):
        archive = self.root / "样本.zip"
        create_archive(archive, "zip", self.file.parent)
        member = read_member(self.file, None)
        verify_candidate(archive, {self.file.name: member})
        for manifest in ({}, {self.file.name: Member(3, "FFFFFFFF")},
                         {self.file.name: member, "空目录": None}, {self.file.name: None}):
            with self.assertRaises(ArchiveError):
                verify_candidate(archive, manifest)
        archive.write_bytes(archive.read_bytes()[:10])
        with self.assertRaises(ArchiveError):
            verify_candidate(archive, {self.file.name: member})

    def test_zero_length_file_has_no_crc_in_7z(self):
        self.file.write_bytes(b"")
        self.session.import_disk_paths([self.file])
        self.opts.fmt = "7z"
        self.opts.output_path = self.out.with_suffix(".7z")
        self.export()
        extract_entries(self.opts.output_path, None, self.root / "verify")
        self.assertEqual((self.root / "verify" / self.file.name).read_bytes(), b"")

    def test_encrypted_delivery_round_trip_with_repeated_chinese_entries(self):
        archive = self.root / "源包.zip"
        create_archive(archive, "zip", self.file.parent)
        original = archive.read_bytes()
        wrapper = self.session.import_archive(archive)
        copy = self.session.new_folder(self.session.root, "试听")
        self.session.paste([wrapper.children[0]], copy)
        self.opts.password = os.urandom(12).hex()
        for fmt in ("zip", "7z"):
            with self.subTest(fmt=fmt):
                self.opts.fmt = fmt
                self.opts.output_path = self.out.with_suffix("." + fmt)
                self.export()
                dest = self.root / fmt
                extract_entries(self.opts.output_path, None, dest, password=self.opts.password)
                for directory in (wrapper.name, copy.name):
                    self.assertEqual((dest / directory / self.file.name).read_bytes(), self.file.read_bytes())
                self.assertEqual(archive.read_bytes(), original)
