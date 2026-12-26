"""解压计划、冲突预检与后台执行测试。"""

from __future__ import annotations

import os
import shutil
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QObject, QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication, QRadioButton  # noqa: E402

from zipmerge.core import (  # noqa: E402
    ExtractionSelection,
    MergeSession,
    SourceArchive,
    build_extraction_plan,
    inspect_extraction_conflicts,
)
from zipmerge.core.extraction import build_extract_here_plan  # noqa: E402
from zipmerge.engine import ArchiveCancelled, ArchiveEntry, ArchiveListing, create_archive  # noqa: E402
from zipmerge.ui.extraction_runner import ExtractionWorker  # noqa: E402
from zipmerge.ui import extraction_runner  # noqa: E402

_app: QApplication | None = None


def setUpModule() -> None:  # noqa: N802
    global _app
    _app = QApplication.instance() or QApplication([])


class ExtractionPlanTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="zipmerge-extract-plan-"))
        self.addCleanup(shutil.rmtree, self.root, True)
        self.session = MergeSession(name="解压", temp_root=self.root / "temp")
        self.addCleanup(self.session.close)

    def _archive(
        self,
        directory: str,
        name: str,
        files: dict[str, bytes],
        *,
        fmt: str = "zip",
        password: str | None = None,
    ) -> str:
        base = self.root / directory
        src = base / "src"
        for relative, content in files.items():
            path = src / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
        archive = base / f"{name}.{fmt}"
        create_archive(archive, fmt, src, password=password)
        wrapper = self.session.import_archive(archive, password=password)
        assert wrapper.source is not None and wrapper.source.source_id is not None
        return wrapper.source.source_id

    def test_single_whole_archive_gets_named_folder(self) -> None:
        source_id = self._archive("a", "中文包", {"目录/文件.txt": b"x"})
        plan = build_extraction_plan(
            self.session.sources, [ExtractionSelection(source_id)], self.root / "out"
        )
        self.assertIsNone(plan.jobs[0].paths)
        self.assertEqual(plan.jobs[0].output_dir, (self.root / "out" / "中文包").resolve())
        self.assertEqual(plan.file_count, 1)

    def test_extract_here_whole_archive_uses_destination_directly(self) -> None:
        source_id = self._archive("a", "中文包", {"目录/文件.txt": b"x"})
        destination = self.root / "out"
        plan = build_extraction_plan(
            self.session.sources,
            [ExtractionSelection(source_id)],
            destination,
            wrap_whole_archives=False,
        )
        self.assertIsNone(plan.jobs[0].paths)
        self.assertEqual(plan.jobs[0].output_dir, destination.resolve())
        worker = ExtractionWorker(plan, "overwrite")
        worker.run()
        self.assertEqual((destination / "目录" / "文件.txt").read_bytes(), b"x")

    def test_parent_selection_removes_selected_descendant(self) -> None:
        source_id = self._archive("a", "包", {"SFX/深层/文件.wav": b"x"})
        plan = build_extraction_plan(
            self.session.sources,
            [
                ExtractionSelection(source_id, "SFX"),
                ExtractionSelection(source_id, "SFX\\深层\\文件.wav"),
            ],
            self.root / "out",
        )
        self.assertEqual(plan.jobs[0].paths, ("SFX",))
        self.assertEqual(plan.jobs[0].output_dir, (self.root / "out").resolve())

    def test_multiple_same_named_sources_get_stable_separate_folders(self) -> None:
        first = self._archive("a", "同名", {"a.txt": b"a"})
        second = self._archive("b", "同名", {"b.txt": b"b"})
        plan = build_extraction_plan(
            self.session.sources,
            [ExtractionSelection(first, "a.txt"), ExtractionSelection(second, "b.txt")],
            self.root / "out",
        )
        self.assertEqual([job.output_dir.name for job in plan.jobs], ["同名", "同名_2"])

    def test_existing_file_is_promptable_but_type_conflict_blocks(self) -> None:
        source_id = self._archive("a", "包", {"目录/文件.txt": b"new"})
        destination = self.root / "out"
        existing = destination / "目录" / "文件.txt"
        existing.parent.mkdir(parents=True)
        existing.write_bytes(b"old")
        plan = build_extraction_plan(
            self.session.sources,
            [ExtractionSelection(source_id, "目录\\文件.txt")],
            destination,
        )
        report = inspect_extraction_conflicts(plan)
        self.assertEqual(report.existing_files, (existing.resolve(),))
        self.assertFalse(report.blocking)

        existing.unlink()
        existing.mkdir()
        report = inspect_extraction_conflicts(plan)
        self.assertTrue(report.blocking)
        self.assertIn("已有文件夹", report.structural[0])

    def test_case_only_archive_collision_is_blocking(self) -> None:
        source_id = "case-source"
        self.session.sources[source_id] = SourceArchive(
            source_id=source_id,
            archive_path=self.root / "case.zip",
            display_name="包",
            listing=ArchiveListing(
                entries=[ArchiveEntry("A.txt", size=1), ArchiveEntry("a.txt", size=1)],
                archive_type="zip",
            ),
        )
        plan = build_extraction_plan(
            self.session.sources, [ExtractionSelection(source_id)], self.root / "out"
        )
        self.assertTrue(inspect_extraction_conflicts(plan).internal)


class ExtractionWorkerTests(ExtractionPlanTests):
    def test_shell_layouts_preserve_chinese_files_and_anchor_order(self):
        first = self.session.sources[self._archive("a", "乙 音效", {"共享/雨.wav": b"rain"})].archive_path
        second = self.session.sources[self._archive("b", "甲 配乐", {"共享/弦.wav": b"music"}, fmt="7z")].archive_path
        archives = [first, second]
        with mock.patch.object(extraction_runner, "_show_success"):
            self.assertIsNotNone(extraction_runner.run_shell_extraction(archives, "separate"))
            self.assertEqual((first.parent / "乙 音效/共享/雨.wav").read_bytes(), b"rain")
            self.assertEqual((second.parent / "甲 配乐/共享/弦.wav").read_bytes(), b"music")
            for order in (archives, archives[::-1]):
                with mock.patch.object(extraction_runner, "_ask_overwrite", return_value="skip"):
                    result = extraction_runner.run_shell_extraction(order, "unified")
                root = order[0].with_suffix("")
                self.assertEqual(result.destination, root.resolve())
                self.assertEqual((root / "共享/雨.wav").read_bytes(), b"rain")
                self.assertEqual((root / "共享/弦.wav").read_bytes(), b"music")

    def test_choose_destination_single_multi_modes_cancel_and_matching_stems(self):
        first = self.session.sources[self._archive("a", "配乐", {"一.txt": b"1"})].archive_path
        second = self.session.sources[self._archive("b", "配乐", {"二.txt": b"2"}, fmt="7z")].archive_path
        for mode, archives in (("single", [first]), ("merge", [first, second]),
                               ("separate", [first, second]), ("cancel", [first, second])):
            with self.subTest(mode=mode):
                destination = self.root / mode
                observed = []

                def choose():
                    picker = _app.activeModalWidget()
                    radios = picker.findChildren(QRadioButton)
                    observed.append((picker.path.text(), len(radios), picker.winId() != 0,
                                     bool(picker.separate and picker.separate.isChecked())))
                    picker.path.setText(str(destination))
                    if mode == "merge":
                        next(r for r in radios if r is not picker.separate).click()
                    if mode == "cancel":
                        picker.reject()
                    else:
                        picker.accept()

                with mock.patch.object(extraction_runner, "_show_success"):
                    QTimer.singleShot(50, choose)
                    result = extraction_runner.run_shell_extraction(archives, "choose")
                self.assertEqual(observed, [(str(first.parent), 0 if mode == "single" else 2, True, mode != "single")])
                if mode == "cancel":
                    self.assertIsNone(result)
                    self.assertFalse(destination.exists())
                    continue
                self.assertEqual(result.destination, destination.resolve())
                prefix = destination / "配乐" if mode == "separate" else destination
                self.assertEqual((prefix / "一.txt").read_bytes(), b"1")
                if mode != "single":
                    prefix = destination / "配乐_2" if mode == "separate" else destination
                    self.assertEqual((prefix / "二.txt").read_bytes(), b"2")

    def test_unified_conflicts_cover_skip_overwrite_blockers_and_source_archives(self):
        first = self.session.sources[self._archive("a", "先", {"共用.txt": b"first"})].archive_path
        second = self.session.sources[self._archive("b", "后", {"共用.txt": b"last"})].archive_path
        target = first.with_suffix("") / "共用.txt"
        with mock.patch.object(extraction_runner, "_show_success"):
            for choice, expected in (("skip", b"first"), ("overwrite", b"last")):
                with mock.patch.object(extraction_runner, "_ask_overwrite", return_value=choice) as prompt:
                    result = extraction_runner.run_shell_extraction([first, second], "unified")
                    self.assertEqual(prompt.call_args.args[1], 1 if choice == "skip" else 2)
                    self.assertEqual(result.skipped, int(choice == "skip"))
                    self.assertEqual(target.read_bytes(), expected)

        third = self.session.sources[self._archive("c", "目录", {"共用.txt/嵌套.txt": b"x"})].archive_path
        with (mock.patch.object(extraction_runner, "_show_blocking_conflicts") as blocked,
              mock.patch.object(extraction_runner, "extract_entries") as extract):
            self.assertIsNone(extraction_runner.run_shell_extraction([first, third], "unified"))
            blocked.assert_called_once()
            extract.assert_not_called()
        source_id = self._archive("d", "同名", {"同名.zip": b"replacement"})
        original = self.session.sources[source_id].archive_path
        with mock.patch.object(extraction_runner, "_show_blocking_conflicts") as blocked:
            before = original.read_bytes()
            self.assertIsNone(extraction_runner.run_extract_here_dialog(original, False))
            blocked.assert_called_once()
            self.assertEqual(original.read_bytes(), before)

    def test_extraction_metrics_exclude_archive_opening_progress(self) -> None:
        source = self._archive("test", "中文素材", {"目录/文件.txt": b"new"})
        plan = build_extraction_plan(self.session.sources, [ExtractionSelection(source)], self.root / "out")
        details = []

        def extract(*_args, on_progress, **_kwargs):
            on_progress(88, "  88% 4096 Open")
            on_progress(12, r"  12% 2 - 目录\文件.txt")

        worker = ExtractionWorker(plan, "skip")
        worker.details.connect(lambda *update: details.append(update))
        with mock.patch.object(extraction_runner, "extract_entries", side_effect=extract):
            worker.run()
        self.assertEqual(details, [(12, 2, r"目录\文件.txt")])

    def test_worker_extracts_chinese_subset(self) -> None:
        source_id = self._archive(
            "a", "包", {"中文目录/有 空格.txt": b"data", "other.txt": b"x"}
        )
        plan = build_extraction_plan(
            self.session.sources,
            [ExtractionSelection(source_id, "中文目录")],
            self.root / "out",
        )
        results: list[object] = []
        worker = ExtractionWorker(plan, "overwrite")
        worker.completed.connect(results.append)
        worker.run()
        self.assertEqual((self.root / "out/中文目录/有 空格.txt").read_bytes(), b"data")
        self.assertEqual(len(results), 1)

    def test_extract_here_preflight_keeps_progress_visible_and_cancellable(self) -> None:
        source_id = self._archive("test", "中文素材", {"目录/文件.txt": b"new"})
        archive = self.session.sources[source_id].archive_path
        seen = []
        destroyed = []
        checking = threading.Event()

        def inspect(_plan, *, cancel):
            checking.set()
            if not cancel.wait(5):
                raise AssertionError("Preflight did not receive cancellation")
            raise ArchiveCancelled("cancelled")

        def watch():
            if not checking.is_set():
                return
            timer.stop()
            dialog = _app.activeModalWidget()
            if isinstance(dialog, extraction_runner.ExtractionProgressDialog):
                seen.append((dialog.isVisible(), dialog._label.text(), dialog._bar.maximum()))
                dialog.destroyed.connect(lambda: destroyed.append(threading.get_ident()))
                dialog.reject()

        timer = QTimer()
        timer.timeout.connect(watch)
        timer.start(10)
        try:
            with (mock.patch.object(extraction_runner, "inspect_extraction_conflicts", side_effect=inspect),
                  mock.patch.object(extraction_runner, "extract_entries") as extract,
                  mock.patch.object(extraction_runner, "_show_error") as failure):
                self.assertIsNone(extraction_runner.run_extract_here_dialog(archive, True))
                extract.assert_not_called()
                failure.assert_not_called()
        finally:
            timer.stop()
        self.assertEqual(seen, [(True, "正在检查目标路径…", 0)])
        self.assertEqual(destroyed, [threading.get_ident()])

    def test_extract_here_route_prompts_before_overwriting(self) -> None:
        source = self._archive("test", "中文素材", {"目录/文件.txt": b"new"})
        archive = self.session.sources[source].archive_path
        existing = archive.parent / "目录/文件.txt"
        existing.parent.mkdir()
        existing.write_bytes(b"old")
        with mock.patch.object(extraction_runner, "_show_success"):
            for choice, expected in (("skip", b"old"), ("overwrite", b"new")):
                with mock.patch.object(extraction_runner, "_ask_overwrite", return_value=choice) as ask:
                    result = extraction_runner.run_extract_here_dialog(archive, True)
                    self.assertIsNotNone(result)
                    self.assertEqual(result.skipped, int(choice == "skip"))
                    self.assertEqual(ask.call_args.args[1], 1)
                    # The mock keeps the Python wrapper alive across both jobs.
                    # Its native dialog must already be gone, even without app.exec().
                    held = ask.call_args.args[0]
                    self.assertFalse(any(widget is held for widget in _app.topLevelWidgets()))
                    self.assertEqual(existing.read_bytes(), expected)

    def test_shell_error_retires_busy_bar_on_gui_thread_before_next_job(self) -> None:
        archive = self.root / "损坏.zip"
        archive.write_bytes(b"broken")
        destroyed = []
        unrelated = QObject()
        unrelated.destroyed.connect(lambda: destroyed.append(("other", threading.get_ident())))

        def observe(dialog, *_):
            self.assertEqual(dialog._bar.maximum(), 0)
            dialog._bar.destroyed.connect(lambda: destroyed.append(("bar", threading.get_ident())))
            dialog.destroyed.connect(lambda: destroyed.append(("dialog", threading.get_ident())))
            unrelated.deleteLater()

        with mock.patch.object(extraction_runner, "_show_error", side_effect=observe) as error:
            self.assertIsNone(extraction_runner.run_extract_here_dialog(archive, True))
            error.assert_called_once()
            self.assertCountEqual(destroyed, [(item, threading.get_ident()) for item in ("bar", "dialog")])
        self.assertEqual(archive.read_bytes(), b"broken")

    def test_extract_here_checks_shared_implicit_parent_and_can_cancel_planning(self) -> None:
        root = self.root / "结构冲突"
        root.mkdir()
        (root / "目录").write_bytes(b"blocker")
        archive = root / "中文素材.zip"
        listing = ArchiveListing(entries=[
            ArchiveEntry(r"目录\隐式层\一.txt", size=2), ArchiveEntry(r"目录\隐式层\二.txt", size=3),
            ArchiveEntry(r"目录\空目录", is_dir=True),
        ], physical_size=10)
        plan = build_extract_here_plan(archive, listing, None, True)
        self.assertEqual(plan.jobs[0].output_dir, root)
        self.assertEqual((plan.file_count, plan.jobs[0].total_size, plan.jobs[0].packed_size), (2, 5, 10))
        self.assertEqual(len(inspect_extraction_conflicts(plan).structural), 1)
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(ArchiveCancelled):
            build_extract_here_plan(archive, listing, None, True, cancel=cancel)
        with self.assertRaises(ArchiveCancelled):
            inspect_extraction_conflicts(plan, cancel=cancel)

    def test_worker_cancel_before_start(self) -> None:
        source_id = self._archive("a", "包", {"文件.txt": b"x"})
        plan = build_extraction_plan(
            self.session.sources, [ExtractionSelection(source_id)], self.root / "out"
        )
        cancelled: list[bool] = []
        worker = ExtractionWorker(plan, "overwrite")
        worker.cancelled.connect(cancelled.append)
        worker.cancel()
        worker.run()
        self.assertEqual(cancelled, [False])

    def test_multi_archive_zip_and_password_7z_extract_to_long_chinese_path(self) -> None:
        first = self._archive("a", "普通包", {"中文/a.txt": b"zip"})
        second = self._archive(
            "b",
            "加密包",
            {"音频/有 空格.wav": b"7z"},
            fmt="7z",
            password="测试密码",
        )
        destination = self.root.joinpath(*(["很长的中文目标目录"] * 18))
        destination.mkdir(parents=True)
        plan = build_extraction_plan(
            self.session.sources,
            [ExtractionSelection(first), ExtractionSelection(second)],
            destination,
        )
        results: list[object] = []
        failures: list[str] = []
        worker = ExtractionWorker(plan, "overwrite")
        worker.completed.connect(results.append)
        worker.failed.connect(lambda message, _detail, _partial: failures.append(message))
        worker.run()

        self.assertFalse(failures)
        self.assertEqual((destination / "普通包/中文/a.txt").read_bytes(), b"zip")
        self.assertEqual((destination / "加密包/音频/有 空格.wav").read_bytes(), b"7z")
        self.assertEqual(len(results), 1)
