"""面向用户的后台解压、冲突确认与结果提示。"""

from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QEvent, QEventLoop, QThread, QTimer, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from zipmerge.i18n import tr
from ..core.space import check_space
from .design.widgets import TaskProgress
from .design.fonts import tabular_font
from ..core import ExtractionConflicts, ExtractionJob, ExtractionPlan, OverwriteMode, inspect_extraction_conflicts
from ..core.extraction import build_extract_here_plan, build_shell_extraction_plan
from ..core.imports import archive_display_name
from ..engine import ArchiveCancelled, ArchiveError, ArchiveListing, extract_entries, is_password_failure
from . import fmt
from .archive_loader import ArchiveImportWorker, unlock_archive
from .design.tokens import COMFORTABLE


_PROGRESS = re.compile(r"^\s*\d{1,3}%(?:\s+(\d+))?(?:\s+(\S+)(?:\s+(.+))?)?\s*$")


def _duration(seconds: float) -> str:
    hours, remainder = divmod(int(seconds), 3600)
    minutes, seconds = divmod(remainder, 60)
    return f"{hours:02}:{minutes:02}:{seconds:02}"


@dataclass(frozen=True)
class ExtractionResult:
    destination: Path
    file_count: int
    dir_count: int
    skipped: int = 0


class ExtractionWorker(QThread):
    """顺序执行多个源包任务，并把每包进度折算为整体进度。"""

    progress = Signal(int, str)
    details = Signal(int, int, str)
    completed = Signal(object)
    failed = Signal(str, str, bool)
    cancelled = Signal(bool)

    def __init__(
        self,
        plan: ExtractionPlan,
        overwrite: OverwriteMode,
        existing_count: int = 0,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._plan = plan
        self._overwrite = overwrite
        self._existing_count = existing_count
        self._cancel = threading.Event()

    def cancel(self) -> None:
        self._cancel.set()

    def run(self) -> None:  # noqa: D102 - QThread 入口
        completed_jobs = 0
        total = max(1, len(self._plan.jobs))
        try:
            for index, job in enumerate(self._plan.jobs):
                if self._cancel.is_set():
                    self.cancelled.emit(completed_jobs > 0)
                    return

                def report(percent: int, text: str, *, offset=index, name=job.archive_name) -> None:
                    match = _PROGRESS.match(text)
                    if match and match[2] in ("Open", "Scan"):
                        return
                    overall = int((offset + max(0, min(100, percent)) / 100) * 100 / total)
                    self.progress.emit(overall, tr("正在解压 {0}…", name))
                    if match:
                        self.details.emit(min(overall, 99), int(match[1] or 0), match[3] or "")

                self.progress.emit(int(index * 100 / total), tr("正在解压 {0}…", job.archive_name))
                # Existing files may be skipped or reclaimed by 7-Zip.
                uncertain = self._existing_count > 0
                check_space([(job.output_dir, 0 if uncertain else job.total_size,
                              job.total_size if uncertain else 0)],
                            lambda msg: self.progress.emit(int(index * 100 / total), msg))
                extract_entries(
                    job.archive_path,
                    job.paths,
                    job.output_dir,
                    password=job.password,
                    overwrite=self._overwrite,
                    on_progress=report,
                    cancel=self._cancel,
                )
                completed_jobs += 1
        except ArchiveError as exc:
            if self._cancel.is_set():
                self.cancelled.emit(completed_jobs > 0)
            else:
                message = tr("解压失败：{0}", exc.message)
                if exc.hint:
                    message += f"（{exc.hint}）"
                self.failed.emit(message, exc.output, True)
            return
        except OSError as exc:
            self.failed.emit(str(exc), "", True)
            return
        except Exception as exc:  # 防止线程异常静默丢失
            self.failed.emit(tr("解压时发生未预期错误：{0}", exc), "", True)
            return

        if self._cancel.is_set():
            self.cancelled.emit(completed_jobs > 0)
            return
        skipped = self._existing_count if self._overwrite == "skip" else 0
        self.progress.emit(100, tr("解压完成"))
        self.completed.emit(
            ExtractionResult(
                destination=self._plan.destination,
                file_count=max(0, self._plan.file_count - skipped),
                dir_count=self._plan.dir_count,
                skipped=skipped,
            )
        )


class ExtractionProgressDialog(QDialog):
    cancel_requested = Signal()

    def __init__(self, parent=None, *, archive: Path | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("正在解压"))
        self.setModal(True)
        self.setMinimumWidth(420)
        self.setWindowFlag(Qt.WindowType.WindowContextHelpButtonHint, False)
        self._cancelling = False
        self._archive = archive
        self._label = QLabel(tr("正在准备解压…"))
        self._label.setWordWrap(True)
        self._progress = TaskProgress()
        self._bar = self._progress.bar
        self._bar.setRange(0, 100)
        self._cancel_button = QPushButton(tr("取消"))
        self._cancel_button.clicked.connect(self.request_cancel)

        bottom = QHBoxLayout()
        bottom.addStretch(1)
        bottom.addWidget(self._cancel_button)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(*([COMFORTABLE.space_lg] * 4))
        layout.setSpacing(COMFORTABLE.space_md)
        if archive is not None:
            self._add_details(layout, archive)
        layout.addWidget(self._label)
        if archive is not None:
            layout.addWidget(self._item)
        layout.addWidget(self._progress)
        layout.addLayout(bottom)
        if archive is not None:
            self.resize(580, layout.sizeHint().height())

    def _add_details(self, layout: QVBoxLayout, archive: Path) -> None:
        title = QLabel(archive.name)
        title.setTextFormat(Qt.TextFormat.PlainText)
        title.setWordWrap(True)
        font = title.font()
        font.setBold(True)
        title.setFont(font)
        title.setToolTip(str(archive))
        layout.addWidget(title)

        left = (("elapsed", tr("已用时间")), ("remaining", tr("预计剩余时间")),
                ("files", tr("文件数")), ("items", tr("已处理条目")))
        right = (("total", tr("总大小")), ("speed", tr("平均速度")),
                 ("processed", tr("已处理大小")), ("packed", tr("压缩包大小")),
                 ("ratio", tr("压缩率")))
        self._values: dict[str, QLabel] = {}
        stats = QGridLayout()
        stats.setHorizontalSpacing(COMFORTABLE.space_md)
        stats.setVerticalSpacing(COMFORTABLE.space_xs)
        stats.setColumnStretch(1, 1)
        stats.setColumnStretch(4, 1)
        stats.setColumnMinimumWidth(2, COMFORTABLE.space_lg)
        for column, fields in ((0, left), (3, right)):
            for row, (key, label) in enumerate(fields):
                value = QLabel("—")
                value.setFont(tabular_font(value.font()))
                value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                self._values[key] = value
                stats.addWidget(QLabel(label), row, column)
                stats.addWidget(value, row, column + 1)
        layout.addLayout(stats)

        self._item = QLabel("—")
        self._item.setTextFormat(Qt.TextFormat.PlainText)
        self._item.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self._item.setMinimumHeight(self._item.fontMetrics().height())
        self._item.setProperty("variant", "secondary")
        self._item_path = ""
        self._job: ExtractionJob | None = None
        self._percent = 0
        self._opened_at = time.monotonic()
        self._extract_started_at: float | None = None
        self._clock = QTimer(self)
        self._clock.setInterval(250)
        self._clock.timeout.connect(self._update_clock)
        self.finished.connect(self._clock.stop)
        self._update_clock()
        self._clock.start()

    def show_phase(self, text: str) -> None:
        if not self._cancelling:
            self._label.setText(text)
            self._progress.set_busy(True)

    def set_job(self, job: ExtractionJob) -> None:
        self._job = job
        self._values["files"].setText(f"{len(job.file_targets):,}")
        self._values["total"].setText(fmt.human_size(job.total_size))
        if job.packed_size:
            self._values["packed"].setText(fmt.human_size(job.packed_size))
            if job.total_size:
                self._values["ratio"].setText(f"{job.packed_size / job.total_size:.0%}")

    def begin_extraction(self) -> None:
        self.show_phase(tr("正在启动解压…"))
        self._extract_started_at = time.monotonic()

    def set_extraction_progress(self, percent: int, items: int, path: str) -> None:
        if self._cancelling:
            return
        if self._bar.maximum() == 0:
            self._progress.set_busy(False)
            self._label.setText(tr("正在解压"))
        self._percent = max(self._percent, percent)
        self._bar.setValue(self._percent)
        self.setWindowTitle(f"{self._percent}% · {tr('正在解压')}")
        self._values["items"].setText(f"{items:,}")
        if path and path != self._item_path:
            self._item_path = path
            self._item.setToolTip(path)
            self._elide_item()
        self._update_clock()

    def _update_clock(self) -> None:
        now = time.monotonic()
        self._values["elapsed"].setText(_duration(now - self._opened_at))
        if self._job is None or self._extract_started_at is None or not self._percent:
            return
        processed = self._job.total_size * self._percent // 100
        duration = now - self._extract_started_at
        if processed and duration >= 0.25:
            rate = processed / duration
            self._values["processed"].setText(tr("约 {0}", fmt.human_size(processed)))
            self._values["speed"].setText(tr("约 {0}/s", fmt.human_size(int(rate))))
            self._values["remaining"].setText(_duration((self._job.total_size - processed) / rate))

    def _elide_item(self) -> None:
        self._item.setText(self._item.fontMetrics().elidedText(
            self._item_path or "—", Qt.TextElideMode.ElideMiddle, self._item.width(),
        ))

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if hasattr(self, "_item"):
            self._elide_item()

    def set_progress(self, percent: int, text: str) -> None:
        if self._cancelling:
            return
        self._bar.setValue(percent)
        if text:
            self._label.setText(text)

    def request_cancel(self) -> None:
        if self._cancelling:
            return
        self._cancelling = True
        self._cancel_button.setEnabled(False)
        self._label.setText(tr("正在取消，已经写入的文件会保留…"))
        self.cancel_requested.emit()

    def reject(self) -> None:
        self.request_cancel()

    def closeEvent(self, event) -> None:  # noqa: N802
        self.request_cancel()
        event.ignore()


def _wait_for_worker(dialog: ExtractionProgressDialog, worker: QThread) -> None:
    """Keep the same modal dialog and event loop active between worker phases."""
    loop = QEventLoop()
    worker.finished.connect(loop.quit)
    dialog.cancel_requested.connect(worker.cancel)
    try:
        if not dialog.isVisible():
            dialog.show()
        QTimer.singleShot(0, worker.start)
        loop.exec()
    finally:
        worker.wait()
        dialog.cancel_requested.disconnect(worker.cancel)


class _ShellExtractionPreparation(QThread):
    def __init__(self, archives: list[tuple[Path, ArchiveListing, str | None]],
                 destination: Path | None, separate: bool, wrap_flat: bool | None) -> None:
        super().__init__()
        self._archives = archives
        self._destination = destination
        self._separate = separate
        self._wrap_flat = wrap_flat
        self._cancel = threading.Event()
        self.prepared: tuple[ExtractionPlan, ExtractionConflicts] | None = None
        self.error: Exception | None = None

    def cancel(self) -> None:
        self._cancel.set()

    def run(self) -> None:
        try:
            if self._wrap_flat is None:
                plan = build_shell_extraction_plan(
                    self._archives, self._destination, self._separate, cancel=self._cancel,
                )
            else:
                plan = build_extract_here_plan(*self._archives[0], self._wrap_flat, cancel=self._cancel)
            self.prepared = plan, inspect_extraction_conflicts(plan, cancel=self._cancel)
        except ArchiveCancelled:
            pass
        except Exception as exc:
            self.error = exc


class ExtractionDestinationDialog(QDialog):
    def __init__(self, current: Path, multiple: bool) -> None:
        super().__init__()
        self.setWindowTitle(tr("解压到..."))
        self.setMinimumWidth(460)
        layout = QVBoxLayout(self)
        label = QLabel(tr("目标文件夹"))
        self.path = QLineEdit(str(current))
        label.setBuddy(self.path)
        layout.addWidget(label)
        row = QHBoxLayout()
        row.addWidget(self.path)
        browse = QPushButton(tr("浏览…"))
        browse.clicked.connect(self._browse)
        row.addWidget(browse)
        layout.addLayout(row)
        self.separate = None
        if multiple:
            self.separate = QRadioButton(tr("每个压缩包创建一个同名目录"))
            self.separate.setChecked(True)
            layout.addWidget(self.separate)
            layout.addWidget(QRadioButton(tr("合并到所选目录")))
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText(tr("解压"))
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(tr("取消"))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.path.textChanged.connect(lambda value: buttons.button(
            QDialogButtonBox.StandardButton.Ok).setEnabled(Path(value.strip()).is_absolute()))

    def _browse(self) -> None:
        choice = QFileDialog.getExistingDirectory(self, tr("目标文件夹"), self.path.text())
        if choice:
            self.path.setText(choice)


def run_shell_extraction(archives: list[Path], mode: str) -> ExtractionResult | None:
    anchor = archives[0]
    destination = None
    separate = mode == "separate"
    if mode == "choose":
        picker = ExtractionDestinationDialog(anchor.parent, len(archives) > 1)
        if not picker.exec():
            return None
        destination = Path(picker.path.text().strip())
        separate = picker.separate is not None and picker.separate.isChecked()
    elif mode == "unified":
        destination = anchor.parent / archive_display_name(anchor)
    return _run_shell_jobs(archives, destination, separate)


def run_extract_here_dialog(archive: Path, wrap_flat: bool) -> ExtractionResult | None:
    return _run_shell_jobs([archive], None, False, wrap_flat)


def _run_shell_jobs(archives: list[Path], destination: Path | None, separate: bool,
                    wrap_flat: bool | None = None) -> ExtractionResult | None:
    detailed = len(archives) == 1
    dialog = ExtractionProgressDialog(archive=archives[0] if detailed else None)

    def load(requests):
        dialog.show_phase(tr("正在读取压缩包目录…"))
        reader = ArchiveImportWorker(requests)
        if len(requests) > 1:
            reader.progress.connect(lambda _, text: dialog.show_phase(text))
        _wait_for_worker(dialog, reader)
        return reader.loaded, reader.failures, reader.was_cancelled

    try:
        inputs = []
        loaded, failures, cancelled = load([(str(archive), None) for archive in archives])
        if cancelled or dialog._cancelling:
            return None
        for _, error in failures:
            if not is_password_failure(error.output):
                # Re-raising a stored worker exception links its traceback back
                # to this frame, keeping the entire modal dialog alive.
                _show_error(dialog, str(error), error.output)
                return None
        by_path = {path: (path, listing, password) for path, listing, password in loaded}
        for archive in archives:
            info = by_path.get(str(archive))
            if info is None or info[1].has_encrypted_entries:
                info = unlock_archive(dialog, archive, loader=load)
            if info is None:
                return None
            inputs.append((archive, info[1], info[2]))

        dialog.show_phase(tr("正在检查目标路径…"))
        prep = _ShellExtractionPreparation(inputs, destination, separate, wrap_flat)
        _wait_for_worker(dialog, prep)
        if prep.error is not None:
            error = prep.error
            _show_error(dialog, str(error), error.output if isinstance(error, ArchiveError) else "")
            return None
        if prep.prepared is None or dialog._cancelling:
            return None
        plan, conflicts = prep.prepared
        if detailed:
            dialog.set_job(plan.jobs[0])
        else:
            dialog._progress.set_busy(False)
        return _execute_extraction(None, plan, conflicts, dialog)
    except Exception as exc:
        detail = exc.output if isinstance(exc, ArchiveError) else ""
        _show_error(dialog, str(exc), detail)
        return None
    finally:
        if dialog.isVisible():
            dialog.accept()
        # Shell jobs run nested loops without an outer QApplication.exec().
        # Retire the bar and its Qt style animation together, on the GUI thread,
        # before another job can collect a traceback or callback holding them.
        dialog.deleteLater()
        QCoreApplication.sendPostedEvents(dialog, QEvent.Type.DeferredDelete)


def _show_blocking_conflicts(parent: QWidget | None, structural: tuple[str, ...], internal: tuple[str, ...]) -> None:
    lines = [*structural]
    lines.extend(tr("包内路径大小写或类型冲突：{0}", path) for path in internal)
    box = QMessageBox(QMessageBox.Icon.Critical, tr("无法安全解压"), tr("目标路径存在结构冲突。"), parent=parent)
    box.setInformativeText(tr("请清理冲突路径或选择其他目录后重试。"))
    box.setDetailedText("\n".join(lines))
    box.exec()


def _ask_overwrite(parent: QWidget | None, count: int) -> OverwriteMode | None:
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Icon.Question)
    box.setWindowTitle(tr("同名文件冲突"))
    box.setText(tr("有 {0} 项与目标目录或先解压的文件重名。", count))
    box.setInformativeText(tr("请选择本次解压的统一处理方式。"))
    skip = box.addButton(tr("跳过已有"), QMessageBox.ButtonRole.AcceptRole)
    overwrite = box.addButton(tr("覆盖已有"), QMessageBox.ButtonRole.DestructiveRole)
    box.addButton(tr("取消"), QMessageBox.ButtonRole.RejectRole)
    box.setDefaultButton(skip)
    box.exec()
    if box.clickedButton() is skip:
        return "skip"
    if box.clickedButton() is overwrite:
        return "overwrite"
    return None


def run_extraction_dialog(parent: QWidget | None, plan: ExtractionPlan) -> ExtractionResult | None:
    """执行冲突预检、后台解压和最终结果提示。"""
    conflicts = inspect_extraction_conflicts(plan)
    dialog = ExtractionProgressDialog(parent)
    try:
        return _execute_extraction(parent, plan, conflicts, dialog)
    finally:
        dialog.deleteLater()


def _execute_extraction(
    parent: QWidget | None,
    plan: ExtractionPlan,
    conflicts: ExtractionConflicts,
    dialog: ExtractionProgressDialog,
) -> ExtractionResult | None:
    prompt_parent = dialog if dialog.isVisible() else parent
    if conflicts.blocking:
        _show_blocking_conflicts(prompt_parent, conflicts.structural, conflicts.internal)
        return None
    overwrite: OverwriteMode = "overwrite"
    if conflicts.existing_files:
        choice = _ask_overwrite(prompt_parent, len(conflicts.existing_files))
        if choice is None:
            return None
        overwrite = choice

    worker = ExtractionWorker(plan, overwrite, len(conflicts.existing_files), dialog)
    holder: dict[str, object] = {}
    if dialog._archive is None:
        worker.progress.connect(dialog.set_progress)
    else:
        dialog.begin_extraction()
        worker.details.connect(dialog.set_extraction_progress)
    worker.completed.connect(lambda result: holder.__setitem__("result", result))
    worker.failed.connect(
        lambda message, detail, partial: holder.__setitem__("error", (message, detail, partial))
    )
    worker.cancelled.connect(lambda partial: holder.__setitem__("cancelled", partial))
    _wait_for_worker(dialog, worker)
    dialog.accept()

    if "error" in holder:
        message, detail, partial = holder["error"]  # type: ignore[misc]
        _show_error(parent, str(message), str(detail), bool(partial))
        return None
    if "cancelled" in holder:
        QMessageBox.information(parent, tr("已取消"), tr("解压已取消；已经写入的文件会保留在目标目录中。"))
        return None
    result = holder.get("result")
    if not isinstance(result, ExtractionResult):
        return None
    _show_success(parent, result)
    return result


def _show_error(parent: QWidget | None, message: str, detail: str, partial: bool = False) -> None:
    box = QMessageBox(QMessageBox.Icon.Critical, tr("解压失败"), message, parent=parent)
    if partial:
        box.setInformativeText(tr("已经成功或部分写入的文件会保留在目标目录中。"))
    if detail:
        box.setDetailedText(detail)
    box.exec()


def _show_success(parent: QWidget | None, result: ExtractionResult) -> None:
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Icon.Information)
    box.setWindowTitle(tr("解压完成"))
    box.setText(tr("已解压到 {0}", result.destination))
    parts = [
        fmt.count_label(result.file_count, tr("个文件")),
        fmt.count_label(result.dir_count, tr("个文件夹")),
    ]
    if result.skipped:
        parts.append(tr("跳过已有 {0} 项", result.skipped))
    box.setInformativeText(" · ".join(parts))
    open_button = box.addButton(tr("打开目标文件夹"), QMessageBox.ButtonRole.ActionRole)
    box.addButton(tr("关闭"), QMessageBox.ButtonRole.AcceptRole)
    box.exec()
    if box.clickedButton() is open_button:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(result.destination)))
