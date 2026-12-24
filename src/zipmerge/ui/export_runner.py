"""导出执行链路：后台线程跑 :func:`run_export`，配合冲突解决与进度对话框。

引擎与核心层不感知 Qt；本模块负责把它们接到界面上：

* :class:`ExportWorker` —— ``QThread`` 包装，向外发进度 / 完成 / 失败 / 取消信号；
* :class:`ConflictDialog` —— 冲突清单 + 整体策略 + 单项指定；
* :func:`run_export_dialog` —— 组装确认、进度与结果提示的入口。
"""

from __future__ import annotations

import threading
from pathlib import Path

from PySide6.QtCore import QThread, QTimer, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from zipmerge.i18n import tr
from .design.widgets import TaskProgress
from ..core import (
    Conflict,
    ConflictKind,
    ExportCancelled,
    ExportFailure,
    ExportOptions,
    ExportResult,
    MergeSession,
    ResolveStrategy,
    detect_conflicts,
    run_export,
    unique_output_path,
)
from ..core.exporter import protected_inputs
from ..core.space import check_layout_space
from ..core.conflict import resolve_mappings
from ..core.file_state import OutputState, SourceChanged
from ..core.preflight import prepare_inputs, refresh_inputs, apply_refresh
from ..engine import ArchiveCancelled
from . import fmt

#: 整体 / 单项策略的显示名
_STRATEGY_LABELS: tuple[tuple[ResolveStrategy, str], ...] = (
    (ResolveStrategy.RENAME, "自动改名（name_1）"),
    (ResolveStrategy.OVERWRITE, "覆盖（后者覆盖前者）"),
    (ResolveStrategy.SKIP, "跳过（保留先到者）"),
)

#: 单项下拉里「跟随整体」的哨兵值（None 不能直接放进 itemData）
_FOLLOW_DEFAULT = "__follow__"


class ExportWorker(QThread):
    """在后台线程执行一次完整导出。

    取消通过 :meth:`cancel` 置位事件；引擎侧按行检查，通常很快返回。
    """

    progress = Signal(int, str)
    completed = Signal(object)  # ExportResult
    failed = Signal(str, str)  # message, detail
    cancelled = Signal()

    def __init__(self, session: MergeSession, options: ExportOptions, parent=None) -> None:
        super().__init__(parent)
        self._session = session
        self._options = options
        self._cancel = threading.Event()

    def cancel(self) -> None:
        self._cancel.set()

    def run(self) -> None:  # noqa: D102 - QThread 入口
        try:
            result = run_export(
                self._session.root,
                self._session.sources,
                self._options,
                on_progress=self._emit_progress,
                cancel=self._cancel,
            )
        except ExportCancelled:
            self.cancelled.emit()
        except ExportFailure as exc:
            self.failed.emit(exc.message, exc.detail)
        except Exception as exc:  # 兜底：别让后台线程静默吞掉异常
            self.failed.emit(tr("导出时发生未预期错误：{0}", exc), "")
        else:
            self.completed.emit(result)

    def _emit_progress(self, percent: int, text: str) -> None:
        self.progress.emit(percent, text)


class ProgressDialog(QDialog):
    """导出进度对话框；点取消只请求取消，等后台线程收尾后才关闭。"""

    cancel_requested = Signal()

    def __init__(self, parent=None, *, title=None, message=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(title or tr("正在导出"))
        self.setModal(True)
        self.setMinimumWidth(420)
        self.setWindowFlag(Qt.WindowType.WindowContextHelpButtonHint, False)

        self._label = QLabel(message or tr("正在准备导出…"))
        self._label.setTextFormat(Qt.TextFormat.PlainText)
        self._label.setWordWrap(True)
        self._progress = TaskProgress()
        self._bar = self._progress.bar
        self._bar.setRange(0, 100)
        self._bar.setValue(0)
        self._cancel_button = QPushButton(tr("取消"))
        self._cancel_button.clicked.connect(self.request_cancel)

        bottom = QHBoxLayout()
        bottom.setContentsMargins(0, 0, 0, 0)
        bottom.addStretch(1)
        bottom.addWidget(self._cancel_button)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(10)
        layout.addWidget(self._label)
        layout.addWidget(self._progress)
        layout.addLayout(bottom)

    def set_progress(self, percent: int, text: str) -> None:
        if not self._cancel_button.isEnabled():
            return
        self._bar.setValue(int(percent))
        if text:
            self._label.setText(text)

    def request_cancel(self) -> None:
        if not self._cancel_button.isEnabled():
            return
        self._cancel_button.setEnabled(False)
        self._label.setText(tr("正在取消，等待当前步骤结束…"))
        self.cancel_requested.emit()

    def show_complete(self, filename: str) -> None:
        self._cancel_button.setEnabled(False)
        self._label.setText(filename)
        self._bar.setValue(100)
        QTimer.singleShot(200, self.accept)

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt 命名
        # 关闭按钮等价于取消：先请求取消，收尾完成后再由外部关闭
        self.request_cancel()
        event.ignore()

    def reject(self) -> None:
        self.request_cancel()


class ConflictDialog(QDialog):
    """冲突清单：整体策略 + 逐项覆盖。"""

    def __init__(self, conflicts: list[Conflict], parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("导出冲突"))
        self.setModal(True)
        self.setMinimumWidth(560)
        self._conflicts = conflicts

        headline = QLabel(
            tr("有 {0} 处内容会写到同一个路径，请选择处理方式：", len(conflicts))
        )
        headline.setWordWrap(True)

        self._group = QButtonGroup(self)
        strategy_row = QHBoxLayout()
        strategy_row.setContentsMargins(0, 0, 0, 0)
        for index, (strategy, label) in enumerate(_STRATEGY_LABELS):
            button = QRadioButton(tr(label))
            button.setChecked(index == 0)
            self._group.addButton(button, index)
            strategy_row.addWidget(button)
        strategy_row.addStretch(1)

        self._table = QTableWidget(len(conflicts), 3, self)
        self._table.setHorizontalHeaderLabels([tr("目标路径"), tr("类型"), tr("处理方式")])
        self._table.verticalHeader().setVisible(False)
        self._table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._table.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        header = self._table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)

        self._row_combos: list[QComboBox] = []
        for row, conflict in enumerate(conflicts):
            path_item = QTableWidgetItem(conflict.target_path)
            path_item.setToolTip(conflict.target_path)
            self._table.setItem(row, 0, path_item)
            self._table.setItem(row, 1, QTableWidgetItem(conflict.description))

            combo = QComboBox()
            combo.addItem(tr("跟随整体"), _FOLLOW_DEFAULT)
            for strategy, label in _STRATEGY_LABELS:
                # 目录路径冲突下覆盖不安全，直接不提供该选项
                if strategy is ResolveStrategy.OVERWRITE and conflict.kind is not ConflictKind.DUPLICATE:
                    continue
                combo.addItem(tr(label).split("（")[0].split(" (")[0], strategy.value)
            self._table.setCellWidget(row, 2, combo)
            self._row_combos.append(combo)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText(tr("按所选方式导出"))
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(tr("取消"))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(10)
        layout.addWidget(headline)
        layout.addLayout(strategy_row)
        layout.addWidget(self._table, 1)
        layout.addWidget(buttons)

    def strategy(self) -> ResolveStrategy:
        index = self._group.checkedId()
        return _STRATEGY_LABELS[max(0, index)][0]

    def overrides(self) -> dict[str, ResolveStrategy]:
        result: dict[str, ResolveStrategy] = {}
        for conflict, combo in zip(self._conflicts, self._row_combos):
            data = combo.currentData()
            if data == _FOLLOW_DEFAULT:
                continue
            result[conflict.target_path] = ResolveStrategy(data)
        return result


class _PrepareWorker(QThread):
    def __init__(self, task):
        super().__init__()
        self.task = task
        self.cancel = threading.Event()
        self.result = None
        self.error = None

    def run(self):
        try:
            self.result = self.task(self.cancel)
        except Exception as exc:
            self.error = exc


def _scan(parent, task):
    dialog = ProgressDialog(parent if isinstance(parent, QWidget) else None,
                            title=tr("检查来源"), message=tr("正在扫描文件…"))
    dialog._bar.setRange(0, 0)
    worker = _PrepareWorker(task)
    dialog.cancel_requested.connect(worker.cancel.set)
    worker.finished.connect(dialog.accept)
    worker.start()
    if not worker.wait(50):
        dialog.exec()
        worker.wait()
    dialog.deleteLater()
    if worker.cancel.is_set():
        raise ArchiveCancelled(tr("操作已取消"))
    if worker.error:
        raise worker.error
    return worker.result


def prepare_options(
    parent: QWidget, session: MergeSession, options: ExportOptions
) -> ExportOptions | None:
    """导出前的询问：冲突策略与同名输出文件。用户取消返回 ``None``。"""
    revision = session.undo.revision
    options.revision_valid = lambda: session.undo.revision is revision

    def scan(cancel):
        prepared = prepare_inputs(session.root, session.sources, cancel)
        return prepared, detect_conflicts(prepared.mappings)

    try:
        try:
            options.prepared, conflicts = _scan(parent, scan)
        except SourceChanged as exc:
            if hasattr(parent, "current_tab"):
                tab = parent.current_tab()
                tab.export_bar.mark_temporary_archive_stale()
                tab.preview_panel.clear()
                tab.preview_panel._cache.clear()
            changes = {exc.path}
            updates = _scan(parent, lambda cancel: refresh_inputs(session, cancel, changes))
            paths = "\n".join(str(path) for path in sorted(changes)[:12])
            if len(changes) > 12:
                paths += tr("\n另有 {0} 项", len(changes) - 12)
            if QMessageBox.question(parent, tr("检查来源"), tr("来源已变化，请重新读取：{0}", "\n" + paths) + "\n" +
                                    tr("重新读取来源并检查交付清单？")) != QMessageBox.StandardButton.Yes:
                return None
            if not options.revision_valid():
                raise OSError(tr("工作区已变化，请重新确认导出。"))
            apply_refresh(session, *updates)
            revision = session.undo.revision
            if hasattr(parent, "current_tab"):
                parent.current_tab().source_panel.refresh()
            options.prepared, conflicts = _scan(parent, scan)
        if not options.revision_valid():
            raise OSError(tr("工作区已变化，请重新确认导出。"))
        mappings = options.prepared.mappings
    except ArchiveCancelled:
        return None
    except Exception as exc:
        QMessageBox.warning(parent, tr("无法导出"), str(exc))
        return None
    if conflicts:
        dialog = ConflictDialog(conflicts, parent)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return None
        options.strategy = dialog.strategy()
        options.overrides = dialog.overrides()

    if hasattr(parent, "_workspaces"):
        options.protected_paths = tuple(path for tab in parent._workspaces()
                                        for path in tab.session.archive_paths)
    def inspect_output(cancel):
        state = OutputState.read(options.output_path)
        inputs = protected_inputs(session.sources, mappings, options)
        return state, state.protected_by(inputs, cancel)

    while True:
        try:
            state, protected = _scan(parent, inspect_output)
        except ArchiveCancelled:
            return None
        except OSError as exc:
            QMessageBox.warning(parent, tr("无法导出"), str(exc))
            return None
        if state.file is None and not protected:
            break
        choice = _ask_existing(parent, options.output_path, protected=protected)
        if choice == "overwrite" and not protected:
            break
        if choice == "bump":
            options.output_path, _ = unique_output_path(
                options.output_path.parent, options.output_path.stem, options.output_path.suffix)
        elif choice == "save_as":
            path, _ = QFileDialog.getSaveFileName(
                parent, tr("另存为"), str(options.output_path), f"*.{options.fmt}",
                options=QFileDialog.Option.DontConfirmOverwrite)
            if not path:
                return None
            options.output_path = Path(path)
        else:
            return None
    warnings = []

    def estimate(cancel):
        resolved = resolve_mappings(mappings, options.strategy, options.overrides)
        stage = options.stage_dir or options.output_path.parent
        check_layout_space(options.prepared, resolved.mappings, stage, options.output_path.parent, warnings.append)

    try:
        _scan(parent, estimate)
    except ArchiveCancelled:
        return None
    except OSError as exc:
        QMessageBox.warning(parent, tr("无法导出"), str(exc))
        return None
    if warnings and QMessageBox.question(parent, tr("检查磁盘空间"),
                                          "\n".join(warnings + [tr("仍要继续吗？")])) != QMessageBox.StandardButton.Yes:
        return None
    options.confirmed = state
    return options


def run_export_dialog(
    parent: QWidget,
    session: MergeSession,
    options: ExportOptions,
    *,
    show_success: bool = True,
) -> ExportResult | None:
    """完整导出交互：确认 → 进度 → 结果。返回导出结果，取消或失败返回 ``None``。"""
    prepared = prepare_options(parent, session, options)
    if prepared is None:
        return None

    dialog = ProgressDialog(parent)
    worker = ExportWorker(session, prepared, parent)
    holder: dict[str, object] = {}

    worker.progress.connect(dialog.set_progress)
    dialog.cancel_requested.connect(worker.cancel)
    worker.completed.connect(lambda result: (holder.__setitem__("result", result), dialog.accept()))
    worker.failed.connect(
        lambda message, detail: (holder.__setitem__("error", (message, detail)), dialog.accept())
    )
    worker.cancelled.connect(lambda: (holder.__setitem__("cancelled", True), dialog.accept()))

    worker.start()
    dialog.exec()
    worker.wait()

    if "error" in holder:
        message, detail = holder["error"]  # type: ignore[misc]
        box = QMessageBox(QMessageBox.Icon.Critical, tr("导出失败"), str(message), parent=parent)
        if detail:
            box.setDetailedText(str(detail))
        box.exec()
        return None
    if holder.get("cancelled"):
        QMessageBox.information(parent, tr("已取消"), tr("导出已取消，未生成文件。"))
        return None
    result = holder.get("result")
    if result is None:
        return None
    if show_success:
        _show_success(parent, result)
    return result  # type: ignore[return-value]


def _ask_existing(parent: QWidget, path: Path, *, protected: Path | None = None) -> str | None:
    """同名文件已存在时的三选一：递增版本 / 覆盖 / 取消。"""
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Icon.Question)
    box.setWindowTitle(tr("目标文件已存在"))
    box.setText(tr("{0} 已存在。", path.name))
    box.setInformativeText(tr("无法覆盖源文件：{0}", protected) if protected else
                           tr("要递增版本号另存，还是直接覆盖？"))
    bump = box.addButton(tr("递增版本号"), QMessageBox.ButtonRole.AcceptRole)
    if protected:
        alternate = box.addButton(tr("另存为"), QMessageBox.ButtonRole.ActionRole)
    else:
        alternate = box.addButton(tr("覆盖"), QMessageBox.ButtonRole.DestructiveRole)
    box.addButton(tr("取消"), QMessageBox.ButtonRole.RejectRole)
    box.setDefaultButton(bump)
    box.exec()
    clicked = box.clickedButton()
    if clicked is bump:
        return "bump"
    if clicked is alternate:
        return "save_as" if protected else "overwrite"
    return None


def _show_success(parent: QWidget, result: ExportResult) -> None:
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Icon.Information)
    box.setWindowTitle(tr("导出完成"))
    box.setText(tr("已生成 {0}", result.output_path.name))
    parts = [
        f"{fmt.count_label(result.file_count, tr("个文件"))} · {fmt.count_label(result.dir_count, tr("个文件夹"))}",
        tr("体积约 {0}", fmt.human_size(estimate_size(result))),
    ]
    if result.renamed:
        parts.append(tr("自动改名 {0} 项", result.renamed))
    if result.overwritten:
        parts.append(tr("覆盖 {0} 项", result.overwritten))
    if result.skipped:
        parts.append(tr("跳过 {0} 项", result.skipped))
    box.setInformativeText(" · ".join(parts))
    open_button = box.addButton(tr("打开所在文件夹"), QMessageBox.ButtonRole.ActionRole)
    box.addButton(tr("关闭"), QMessageBox.ButtonRole.AcceptRole)
    box.exec()
    if box.clickedButton() is open_button:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(result.output_path.parent)))


def estimate_size(result: ExportResult) -> int:
    """导出完成后的实际文件体积（读磁盘，失败返回 -1）。"""
    try:
        return result.output_path.stat().st_size
    except OSError:
        return -1
