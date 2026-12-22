"""目标树面板：整理虚拟目标结构的视图与操作入口。"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QItemSelection, QItemSelectionModel, QModelIndex, QPoint, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QColor, QDesktopServices, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QFormLayout,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMenu,
    QMessageBox,
    QSizePolicy,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from zipmerge.i18n import tr
from .design.widgets import EmptyState
from ..core import MergeSession, NodeKind, ResolveStrategy, TargetNode, build_target_drag_root, top_level_nodes
from ..engine import ArchiveError, extract_entries
from ..util.paths import safe_relative_path
from .design import icon as design_icon
from .design.tokens import COMFORTABLE, SELECTION_STRIPE, Palette, palette_for
from .target_model import TargetTreeModel
from .drag_export import CLIPBOARD_MARKER, DragExportController
from .batch_rename import BatchRenameDialog
from .selection_tree import DirectorySelectionTree


class TargetTreeView(DirectorySelectionTree):
    """目标树：内部移动与准备真实文件后的外部拖出共用一次拖拽。"""

    paste_requested = Signal()

    def keyPressEvent(self, event):
        if self.matches_binding(event, "paste", QKeySequence.StandardKey.Paste):
            self._all_next = False
            event.accept()
            self.paste_requested.emit()
            return
        super().keyPressEvent(event)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.drag_starter = None
        self.setObjectName("targetTree")
        self._auto_name_width = True
        self.header().sectionResized.connect(self._on_section_resized)

    def _on_section_resized(self, section, old_size, new_size):
        if section == 0 and old_size > 0 and self.isVisible():
            self._auto_name_width = False

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._auto_name_width and self.model() is not None:
            width = self.viewport().width()
            preferred = min(round(width * 0.8), COMFORTABLE.control_height * 10)
            name_width = max(round(width * 0.68), preferred)
            self.setColumnWidth(0, min(name_width, max(0, width - self.header().minimumSectionSize())))
            self._auto_name_width = True

    def drawRow(self, painter, option, index):
        super().drawRow(painter, option, index)
        if self.selectionModel().isSelected(index):
            rect = option.rect
            painter.fillRect(0, rect.top(), SELECTION_STRIPE, rect.height(), self.selection_accent)

    def startDrag(self, supported_actions) -> None:  # noqa: N802 - Qt 命名
        if self.drag_starter is not None:
            self.drag_starter(supported_actions)
            return
        super().startDrag(supported_actions)


class TargetPanel(QWidget):
    """目标树视图 + 整理操作。"""

    current_node_changed = Signal(object)
    locate_requested = Signal(object)
    #: 请求预览面板播放 / 暂停当前音频（空格快捷键）
    playback_toggle_requested = Signal()
    cleanup_result = Signal(str)
    actions_changed = Signal()

    def __init__(self, session: MergeSession, parent=None) -> None:
        super().__init__(parent)
        self.session = session
        self.setObjectName("targetPanel")
        self.setProperty("role", "panel")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._palette: Palette = palette_for("dark")
        self._clipboard: list[TargetNode] = []
        self._clipboard_cut = False
        self._copy_marker = None
        self._selected_nodes = []
        self.model = TargetTreeModel(session, self)
        self.model.conflict_resolver = self._ask_file_conflicts
        self.model.rename_rejected.connect(self._on_rename_rejected)

        title = QLabel(tr("目标结构"))
        title.setProperty("variant", "subtitle")
        title.setWordWrap(True)
        self._stats = QLabel("")
        self._stats.setProperty("variant", "secondary")
        self._selection_stats = QLabel(tr("已选 {0} 项", 0))
        self._selection_stats.setProperty("variant", "secondary")
        self._selection_stats_timer = QTimer(self)
        self._selection_stats_timer.setSingleShot(True)
        self._selection_stats_timer.timeout.connect(self._update_selection_stats)

        self.view = TargetTreeView(self)
        self.view.copy_requested.connect(self.copy_selected)
        self.view.paste_requested.connect(self.paste)
        self.view.selection_accent = QColor(self._palette.accent_edge)
        self.view.setModel(self.model)
        self._drag_export = DragExportController(self.view, session)
        self.view.drag_starter = self._start_drag
        # 必须晚于 setModel：视图自身的 reset 处理先清空展开/选中，之后我们再按 uid 还原
        self.model.modelAboutToBeReset.connect(self._snapshot_view_state)
        self.model.modelReset.connect(self._restore_view_state)
        self.view.setDragDropMode(QAbstractItemView.DragDropMode.DragDrop)
        self.view.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.view.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        # 单选即改名会挡住双击打开，改名只保留 F2 / 右键菜单
        self.view.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.view.setUniformRowHeights(True)
        self.view.setAlternatingRowColors(False)
        self.view.setDropIndicatorShown(True)
        self.view.setAcceptDrops(True)
        self.view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.view.customContextMenuRequested.connect(self._on_context_menu)
        self.view.setColumnWidth(0, 320)
        self.view.setColumnWidth(1, self.view.header().minimumSectionSize())
        self.view.header().setStretchLastSection(True)
        self.view.doubleClicked.connect(self._on_double_clicked)

        self._empty_hint = EmptyState("folder_open", tr("添加压缩包后，内容会自动导入目标结构"))

        layout = QVBoxLayout(self)
        inset = COMFORTABLE.space_md
        layout.setContentsMargins(inset, inset, inset, inset)
        layout.setSpacing(COMFORTABLE.space_sm)
        header = QVBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(COMFORTABLE.space_xs)
        self.batch_action = QAction(tr("批量重命名"), self)
        self.batch_action.setShortcut(QKeySequence("Ctrl+F2"))
        self.batch_action.setShortcutContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self.batch_action.setToolTip(tr("批量重命名所选条目 (Ctrl+F2)"))
        self.batch_action.setEnabled(False)
        self.batch_action.triggered.connect(self.batch_rename_selected)
        self.addAction(self.batch_action)
        self.batch_action.setIcon(design_icon("rename", 16, self._palette.text_secondary))
        # Qt moves actions into its overflow menu when a saved pane is narrow.
        actions = QToolBar(self)
        actions.setObjectName("targetActions")
        self._header_actions = actions
        self._heading = title
        actions.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        actions.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        actions.addAction(self.batch_action)
        self.batch_button = actions.widgetForAction(self.batch_action)
        self.cleanup_action = actions.addAction(tr("清理 macOS 杂项"))
        self.cleanup_action.setToolTip(tr("从整个目标结构移除 __MACOSX 文件夹、.DS_Store 和 ._ 开头的辅助文件；可撤销，不改动源包"))
        self.cleanup_action.triggered.connect(self.clean_macos_metadata)
        self.cleanup_button = actions.widgetForAction(self.cleanup_action)
        header_row = QHBoxLayout()
        header_row.addWidget(title, 1)
        header_row.addWidget(actions)
        header.addLayout(header_row)
        stats_row = QFormLayout()
        stats_row.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        stats_row.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.FieldsStayAtSizeHint)
        stats_row.setFormAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        stats_row.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        stats_row.setHorizontalSpacing(COMFORTABLE.space_sm)
        stats_row.setVerticalSpacing(COMFORTABLE.space_xs)
        stats_row.addRow(self._stats, self._selection_stats)
        header.addLayout(stats_row)
        layout.addLayout(header)
        body = QGridLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.addWidget(self.view, 0, 0)
        body.addWidget(self._empty_hint, 0, 0)
        layout.addLayout(body, 1)

        self.view.selectionModel().currentChanged.connect(self._on_current_changed)
        self.view.selectionModel().selectionChanged.connect(self._on_selection_changed)
        self.model.modelReset.connect(self._on_selection_changed)

        self._shortcut_rename = QShortcut(QKeySequence(Qt.Key.Key_F2), self)
        self._shortcut_rename.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self._shortcut_rename.activated.connect(self.rename_current)
        self._shortcut_delete = QShortcut(QKeySequence(Qt.Key.Key_Delete), self)
        self._shortcut_delete.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self._shortcut_delete.activated.connect(self.delete_selected)
        self._shortcut_play = QShortcut(QKeySequence(Qt.Key.Key_Space), self)
        self._shortcut_play.setAutoRepeat(False)
        self._shortcut_play.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self._shortcut_play.activated.connect(self.playback_toggle_requested.emit)

        self._on_selection_changed()
        self.refresh()

    # ---- 对外 -------------------------------------------------------
    def set_palette(self, palette: Palette) -> None:
        self._palette = palette
        self.batch_action.setIcon(design_icon("rename", 16, palette.text_secondary))
        self.cleanup_action.setIcon(design_icon("broom", 16, palette.text_secondary))
        self.view.selection_accent = QColor(palette.accent_edge)
        self.model.set_palette(palette)
        self.view.viewport().update()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        toolbar = self._header_actions
        metrics = toolbar.fontMetrics()
        labels = sum(metrics.horizontalAdvance(action.text()) for action in toolbar.actions())
        available = self.contentsRect().width() - self._heading.fontMetrics().horizontalAdvance(self._heading.text())
        wide = available >= labels + 2 * toolbar.iconSize().width() + COMFORTABLE.space_lg * 4
        style = Qt.ToolButtonStyle.ToolButtonTextBesideIcon if wide else Qt.ToolButtonStyle.ToolButtonIconOnly
        if toolbar.toolButtonStyle() != style:
            toolbar.setToolButtonStyle(style)

    def refresh(self) -> None:
        # 统计与空态用当前树直接算，模型重建延后一个事件循环（见 TargetTreeModel.request_refresh）
        self._update_stats()
        self._update_empty_state()
        self.model.request_refresh()

    def reload_now(self) -> None:
        self.model.refresh()
        self._update_stats()
        self._update_empty_state()

    def selected_nodes(self) -> list[TargetNode]:
        return self.model.nodes_for_indexes(
            [index for index in self.view.selectionModel().selectedRows(0)]
        )

    def current_node(self) -> TargetNode | None:
        index = self.view.currentIndex()
        return self.model.node(index) if index.isValid() else None

    def new_folder(self) -> None:
        parent = self._folder_target()
        node = self.session.new_folder(parent, tr("新建文件夹"))
        self.reload_now()
        index = self.model.index_for_node(node)
        if index.isValid():
            self.view.setCurrentIndex(index)
            self.view.edit(index)

    def import_disk_paths(self, paths: list[str]) -> list[TargetNode]:
        """把外部文件写入目标树根目录，并统一处理同名文件。"""
        return self.session.import_disk_paths(
            paths,
            parent=self.session.root,
            conflict_resolver=self._ask_file_conflicts,
        )

    def can_rename(self):
        selection = self.view.selectionModel().selection()
        return (len(selection) == 1 and selection[0].height() == 1
                and self.view.selectionModel().isSelected(self.view.currentIndex()))

    def can_locate(self):
        node = self.current_node()
        return (node is not None and self.view.selectionModel().isSelected(self.view.currentIndex())
                and self.session.source_of(node) is not None)

    def can_flatten(self):
        node = self.current_node()
        return (node is not None and node.is_dir and bool(node.children)
                and self.view.selectionModel().isSelected(self.view.currentIndex()))

    def rename_current(self) -> None:
        index = self.view.currentIndex()
        if self.can_rename():
            self.view.edit(index.siblingAtColumn(0))

    def _on_selection_changed(self) -> None:
        selection = self.view.selectionModel()
        # Keep object identities before edits can invalidate a contiguous Qt selection range.
        self._selected_nodes = [
            node for span in selection.selection() if span.left() == 0
            for node in self.model.node(span.parent()).children[span.top():span.bottom() + 1]
        ]
        self.batch_action.setEnabled(selection.hasSelection())
        self._shortcut_delete.setEnabled(selection.hasSelection())
        self._shortcut_rename.setEnabled(self.can_rename())
        self.actions_changed.emit()
        # Coalesce consecutive range edits before calculating the de-duplicated count.
        self._selection_stats_timer.start(0)

    def _update_selection_stats(self) -> None:
        nodes = self._selected_nodes
        count = len(nodes)
        roots = len(top_level_nodes(nodes))
        self._selection_stats.setToolTip(tr("复制、移动或删除时合并父子项，共 {0} 项", roots) if roots != count else "")
        self._selection_stats.setText(tr("已选 {0} 项", count))

    def batch_rename_selected(self) -> None:
        selected = set(self.selected_nodes())
        if selected:
            nodes = [n for n in self.session.root.walk(False) if n in selected]
            dialog = BatchRenameDialog(self.session, nodes, self)
            dialog.exec()
            dialog.deleteLater()

    def delete_selected(self) -> None:
        nodes = self.selected_nodes()
        if nodes:
            self.session.delete(nodes)

    def copy_selected(self) -> None:
        nodes = self.selected_nodes()
        if not nodes:
            return
        root = build_target_drag_root(nodes)
        marker = self._drag_export.copy_to_clipboard(root)
        if marker is not None:
            self._clipboard = list(root.children)
            self._clipboard_cut = False
            self._copy_marker = marker
            self.actions_changed.emit()

    def clean_macos_metadata(self) -> None:
        count = self.session.clean_macos_metadata()
        self.cleanup_result.emit(tr("已从目标结构移除 {0} 项 macOS 杂项，可撤销。", count)
                                 if count else tr("目标结构中没有找到 macOS 杂项。"))

    def cut_selected(self) -> None:
        nodes = self.selected_nodes()
        if nodes:
            self._clipboard = top_level_nodes(nodes)
            self._clipboard_cut = True
            self.actions_changed.emit()

    def paste(self) -> None:
        if not self._can_paste():
            return
        target = self._folder_target()
        if self._clipboard_cut:
            if self.session.move(
                self._clipboard,
                target,
                len(target.children),
                conflict_resolver=self._ask_file_conflicts,
            ):
                self._clipboard = []
                self._clipboard_cut = False
                self.actions_changed.emit()
        else:
            self.session.paste(
                self._clipboard,
                target,
                len(target.children),
                conflict_resolver=self._ask_file_conflicts,
            )

    def _can_paste(self) -> bool:
        if not self._clipboard:
            return False
        if self._clipboard_cut:
            dest = self._folder_target()
            return all(self.session.is_attached(n) and n is not dest and not n.is_ancestor_of(dest)
                       for n in self._clipboard)
        mime = QApplication.clipboard().mimeData()
        return mime is not None and bytes(mime.data(CLIPBOARD_MARKER)) == self._copy_marker

    def flatten_current(self, levels: int | None = 0) -> None:
        node = self.current_node()
        if node is None or not node.is_dir:
            return
        if self.session.flatten(
            node,
            levels,
            conflict_resolver=self._ask_file_conflicts,
        ):
            self.reload_now()

    def prompt_flatten_depth(self) -> None:
        node = self.current_node()
        if node is None or not node.is_dir:
            return
        depth, ok = QInputDialog.getInt(
            self, tr("摊平到指定层数"), tr("保留的目录层数："), 2, 1, 20, 1
        )
        if ok:
            self.flatten_current(depth - 1)

    def locate_current(self) -> None:
        node = self.current_node()
        if node is not None:
            self.locate_requested.emit(node)

    def open_node(self, node: TargetNode | None) -> None:
        """用系统默认程序打开节点对应的文件；包内条目先取到本地临时目录。"""
        if node is None:
            return
        if node.is_dir:
            # 只有真实磁盘文件夹有实体；虚拟目录 / 包内目录交给系统没有意义
            path = Path(node.source.disk_path) if node.source and node.source.disk_path else None
            if path is not None and path.is_dir():
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
            return
        path, error = self._openable_path(node)
        if path is None:
            if error:
                QMessageBox.warning(self, tr("无法打开"), error)
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    # ---- 内部 -------------------------------------------------------
    def _folder_target(self) -> TargetNode:
        """当前操作应落到的目录：选中的目录，或选中项所在目录，否则根。"""
        current = self.current_node()
        if current is None:
            return self.session.root
        if current.is_dir:
            return current
        return current.parent or self.session.root

    def _on_current_changed(self, current: QModelIndex, _previous: QModelIndex) -> None:
        self._shortcut_rename.setEnabled(self.can_rename())
        self.actions_changed.emit()
        self.current_node_changed.emit(self.model.node(current) if current.isValid() else None)

    def _start_drag(self, supported_actions) -> None:
        indexes = list(self.view.selectionModel().selectedRows(0))
        root = build_target_drag_root(self.model.nodes_for_indexes(indexes))
        mime = self.model.mimeData(indexes)
        self._drag_export.start(
            root,
            mime,
            supported_actions | Qt.DropAction.CopyAction | Qt.DropAction.MoveAction,
            Qt.DropAction.MoveAction,
        )

    def _on_rename_rejected(self, reason: str) -> None:
        self._stats.setWordWrap(True)
        self._stats.setText(reason)
        self._stats.setProperty("variant", "danger")
        self._repolish(self._stats)

    def _ask_file_conflicts(self, count: int) -> ResolveStrategy | None:
        """一次询问处理本次操作中的全部同名文件；关闭或取消不修改目标树。"""
        box = QMessageBox(
            QMessageBox.Icon.Warning,
            tr("目标结构中有同名文件"),
            tr("发现 {0} 个新文件与目标结构中的文件同名。", count),
            parent=self,
        )
        box.setInformativeText(tr("请选择覆盖旧文件，或保留两份并自动重命名新文件。"))
        overwrite = box.addButton(tr("覆盖旧文件"), QMessageBox.ButtonRole.DestructiveRole)
        rename = box.addButton(tr("重命名新文件"), QMessageBox.ButtonRole.AcceptRole)
        cancel = box.addButton(QMessageBox.StandardButton.Cancel)
        cancel.setText(tr("取消"))
        box.setDefaultButton(rename)
        box.exec()
        clicked = box.clickedButton()
        if clicked is overwrite:
            return ResolveStrategy.OVERWRITE
        if clicked is rename:
            return ResolveStrategy.RENAME
        return None

    def _pointed_node(self, point: QPoint) -> TargetNode | None:
        """右键落点：点中未选中的项时改为选中它，点在空白处则清空选择。

        点中已在选中集内的项时只移动当前项，保留多选，右键菜单的批量操作才有意义。
        """
        index = self.view.indexAt(point)
        selection = self.view.selectionModel()
        if index.isValid():
            if selection.isRowSelected(index.row(), index.parent()):
                selection.setCurrentIndex(
                    index, QItemSelectionModel.SelectionFlag.NoUpdate
                )
            else:
                self.view.setCurrentIndex(index)
            return self.model.node(index)
        # 空白处右键：清掉选择与当前项，让「新建文件夹」落到根而不是上一次选中的目录
        selection.clearSelection()
        self.view.setCurrentIndex(QModelIndex())
        return None

    def _on_double_clicked(self, index: QModelIndex) -> None:
        node = self.model.node(index) if index.isValid() else None
        if node is not None and not node.is_dir:
            self.open_node(node)

    def _openable_path(self, node: TargetNode) -> tuple[Path | None, str]:
        """返回节点可交给系统打开的本地文件路径与失败原因。"""
        ref = node.source
        if ref is None:
            return None, tr("该节点没有可打开的文件")
        if node.kind is NodeKind.DISK_FILE and ref.disk_path:
            path = Path(ref.disk_path)
            return (path, "") if path.is_file() else (None, tr("文件不存在：{0}", path))
        if ref.source_id and ref.entry_path:
            source = self.session.sources.get(ref.source_id)
            if source is None:
                return None, tr("源包已卸载，无法打开该文件")
            # 解压根即落地目录，7-Zip 会在其下重建包内相对结构
            root = self.session.stage_path(
                "open", *safe_relative_path(ref.source_id).parts
            )
            destination = root / safe_relative_path(ref.entry_path)
            try:
                extract_entries(
                    source.archive_path,
                    [ref.entry_path],
                    root,
                    password=source.password,
                )
            except ArchiveError as exc:
                return None, exc.message
            if destination.is_file():
                return destination, ""
            return None, tr("无法从源包中取出该文件")
        return None, tr("该节点没有可打开的文件")

    def _on_context_menu(self, point: QPoint) -> None:
        node = self._pointed_node(point)
        nodes = self.selected_nodes()
        has_selection = bool(nodes)
        can_open = node is not None and (
            not node.is_dir or bool(node.source and node.source.disk_path)
        )

        menu = QMenu(self)
        actions: list[tuple[str, str, object, bool]] = [
            (tr("打开"), "open", lambda _checked=False, n=node: self.open_node(n), can_open),
            ("", "", None, False),
            (tr("新建文件夹"), "folder_add", self.new_folder, True),
            (tr("重命名"), "rename", self.rename_current, self.can_rename()),
            (tr("删除"), "delete", self.delete_selected, has_selection),
            ("", "", None, False),
            (tr("剪切"), "cut", self.cut_selected, has_selection),
            (tr("复制"), "copy", self.copy_selected, has_selection),
            (tr("粘贴"), "clipboard_paste", self.paste, self._can_paste()),
            ("", "", None, False),
            (tr("摊平到当前目录"), "arrow_expand", lambda: self.flatten_current(0), self.can_flatten()),
            (tr("摊平到指定层数…"), "arrow_expand", self.prompt_flatten_depth, self.can_flatten()),
            ("", "", None, False),
            (tr("在源包中定位"), "search", self.locate_current, self.can_locate()),
        ]
        for label, icon_name, slot, enabled in actions:
            if not label:
                menu.addSeparator()
                continue
            action = QAction(label, menu)
            action.setIcon(design_icon(icon_name, 16, self._palette.text_secondary))
            action.setEnabled(enabled)
            action.triggered.connect(slot)  # type: ignore[arg-type]
            menu.addAction(action)
            if label == tr("重命名"):
                menu.addAction(self.batch_action)
        menu.exec(self.view.viewport().mapToGlobal(point))

    def _snapshot_view_state(self) -> None:
        # Nodes retain their identity across model resets, even after a move.
        self._expanded = []

        def collect(parent):
            for row, child in enumerate(parent.children):
                if child.children and self.view.isExpanded(self.model.createIndex(row, 0, child)):
                    self._expanded.append(child)
                    collect(child)

        collect(self.session.root)
        self._selected = set(self._selected_nodes)
        self._current = self.current_node()

    def _restore_view_state(self) -> None:
        """Restore contiguous groups in one selection change, without per-row tree searches."""
        for node in self._expanded:
            if self.session.is_attached(node):
                self.view.expand(self.model.index_for_node(node))
        selection = self.view.selectionModel()
        ranges = QItemSelection()
        parents = {node.parent for node in self._selected if node.parent is not None}
        for parent in parents:
            if not self.session.is_attached(parent):
                continue
            start = None
            for row, node in enumerate(parent.children):
                if node in self._selected:
                    if start is None:
                        start = row
                    if row + 1 < len(parent.children) and parent.children[row + 1] in self._selected:
                        continue
                    ranges.select(self.model.createIndex(start, 0, parent.children[start]),
                                  self.model.createIndex(row, self.model.columnCount() - 1, node))
                    start = None
        if ranges:
            selection.select(ranges, QItemSelectionModel.SelectionFlag.Select)
        if self._current is not None and self.session.is_attached(self._current):
            selection.setCurrentIndex(self.model.index_for_node(self._current),
                                      QItemSelectionModel.SelectionFlag.NoUpdate)
        self._selected.clear()
        self._expanded.clear()
        self._current = None

    def _update_stats(self) -> None:
        self._stats.setWordWrap(False)
        self.cleanup_action.setEnabled(bool(self.session.root.children))
        summary = self.session.root.summary()
        files, dirs = summary.files, summary.dirs
        if not self.session.root.children:
            self._stats.setText("")
        else:
            self._stats.setText(tr("{0} 个文件夹 · {1} 个文件", dirs, files))
        self._stats.setProperty("variant", "secondary")
        self._repolish(self._stats)

    def _update_empty_state(self) -> None:
        empty = not self.session.root.children
        self._empty_hint.setVisible(empty)

    @staticmethod
    def _repolish(widget: QWidget) -> None:
        style = widget.style()
        style.unpolish(widget)
        style.polish(widget)
