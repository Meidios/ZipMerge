"""主窗口：多标签工作区、标题菜单、工具栏与会话状态。

一个标签页 = 一个 :class:`~zipmerge.core.MergeSession` + 源包 / 目标 / 预览三个面板 +
底部导出栏（见 PLAN 6.6、7.5）。本模块负责：

* 标签页增删与切换，关闭标签时回收会话临时目录；
* 两套工作区（三栏并排 / 两栏 + 底部预览）切换与分割条尺寸记忆；
* 撤销重做、编辑、视图、主题菜单与快捷键；
* 主题变化时下发调色板并刷新原生窗口的暗色标题栏与 Mica。
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QEvent, QSize, Qt, Signal
from PySide6.QtGui import QAction, QActionGroup, QFont, QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QTextEdit,
    QMainWindow,
    QMenuBar,
    QMessageBox,
    QSplitter,
    QSizePolicy,
    QStatusBar,
    QTabBar,
    QTabWidget,
    QToolBar,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from zipmerge.i18n import tr
from ..core import MergeSession
from ..util.delivery_log import delivery_log, error_codes
from ..util.settings import (
    DEFAULT_CLEAN_ON_CLOSE,
    KEY_LAYOUT,
    KEY_LAYOUT_SIZES,
    KEY_PREVIEW_PANEL_VISIBLE,
    KEY_SOURCE_PANEL_VISIBLE,
    KEY_TEMP_CLEAN_ON_CLOSE,
    KEY_TEMP_ROOT,
    KEY_THEME_MODE,
    KEY_WINDOW_GEOMETRY,
    Settings,
)
from ..util.paths import asset_path
from ..util.tempdir import default_root
from .design import (
    DARK,
    COMFORTABLE,
    DWMSBT_MAINWINDOW,
    THEME_MODES,
    ThemeService,
    apply_window_effects,
    icon as design_icon,
    register_fonts,
    ui_font,
)
from .export_bar import ExportBar, ExportDraft
from .design.caption import CaptionRow, WindowsCaption
from .design.icons import caption_icon, settings_icon
from .design.menus import CaptionMenuBar
from .design.motion import drop_feedback, fade_in, panel_transition
from .export_runner import run_export_dialog
from .recovery import SessionRecovery
from .drag_export import is_internal_drag
from .preview_panel import PreviewPanel
from .preview_volume import PreviewVolume
from .source_panel import SourcePanel
from .target_panel import TargetPanel
from .update_checker import UpdateChecker
from .update_button import UpdateButton
from .shortcuts import WorkspaceBindings

#: 工作区布局：三栏并排 / 两栏 + 底部预览（PLAN 6.6）
LAYOUT_COLUMNS = "columns"
LAYOUT_BOTTOM = "bottom"
LAYOUTS: tuple[str, ...] = (LAYOUT_COLUMNS, LAYOUT_BOTTOM)
LAYOUT_LABELS = {LAYOUT_COLUMNS: "三栏并排", LAYOUT_BOTTOM: "两栏 + 底部预览"}

#: 各布局的默认分割尺寸（无记忆时使用）
DEFAULT_SIZES: dict[str, list[int]] = {
    LAYOUT_COLUMNS: [240, 576, 384],
    LAYOUT_BOTTOM: [440, 240],
    "bottom_inner": [300, 520],
}

#: 主题模式的显示名
MODE_LABELS = {"system": "跟随系统", "light": "浅色", "dark": "深色"}

# 工作区卡片统一使用 spacing token 的 8 px 档位；外沿、卡片间与分割条保持同宽。
WORKSPACE_GAP = COMFORTABLE.space_sm


def _parse_sizes(raw: object) -> dict[str, list[int]]:
    """解析 `columns:300,520,380;bottom:440,240` 形式的尺寸记忆。"""
    result: dict[str, list[int]] = {}
    for chunk in str(raw or "").split(";"):
        mode, sep, numbers = chunk.partition(":")
        if not sep:
            continue
        values = [int(piece) for piece in numbers.split(",") if piece.strip().isdigit()]
        if values:
            result[mode.strip()] = values
    return result


def _format_sizes(sizes: dict[str, list[int]]) -> str:
    return ";".join(f"{mode}:{','.join(str(v) for v in values)}" for mode, values in sizes.items())


class WorkspaceTab(QWidget):
    """一个会话的工作区：三个面板 + 导出栏，可在两种布局间切换。"""

    #: 会话内容变化（导入 / 编辑 / 撤销）时发出，参数为自身
    changed = Signal(object)

    def __init__(self, session: MergeSession, settings: Settings, parent=None, *, volume=None) -> None:
        super().__init__(parent)
        self.session = session
        self._settings = settings

        self.source_panel = SourcePanel(session, settings)
        self.target_panel = TargetPanel(session)
        self.preview_panel = PreviewPanel(session, settings, volume=volume)
        self.export_bar = ExportBar(session, ExportDraft(settings))
        self._exported_revision = None
        self._exported_draft = None
        self.export_bar.draft_changed.connect(self._update_label)
        self.source_panel.locate_target.connect(self._reveal_target)

        self._sizes = _parse_sizes(settings.value(KEY_LAYOUT_SIZES, ""))
        self._layout_mode = str(settings.value(KEY_LAYOUT, LAYOUT_COLUMNS) or LAYOUT_COLUMNS)
        if self._layout_mode not in LAYOUTS:
            self._layout_mode = LAYOUT_COLUMNS

        self.setProperty("role", "workspace")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(
            WORKSPACE_GAP, WORKSPACE_GAP, WORKSPACE_GAP, WORKSPACE_GAP
        )
        self._layout.setSpacing(WORKSPACE_GAP)
        self._splitter: QSplitter | None = None
        self._inner_splitter: QSplitter | None = None
        self._rebuild_splitter()
        self._layout.addWidget(self.export_bar, 0)

        self.target_panel.locate_requested.connect(self._locate_in_source)
        self.target_panel.current_node_changed.connect(self.preview_panel.show_node)
        self.preview_panel.open_external_requested.connect(self.target_panel.open_node)
        # 目标树里按空格，播放 / 暂停预览面板正在展示的音频
        self.target_panel.playback_toggle_requested.connect(self.preview_panel.toggle_playback)
        self.export_bar.export_requested.connect(self._run_export)
        self.export_bar.temporary_export_requested.connect(self._run_temporary_export)

        session.on_change = self._on_session_changed
        session.on_undo_change = self._on_session_changed

    # ---- 对外 -------------------------------------------------------
    def set_palette(self, palette) -> None:
        self.source_panel.set_palette(palette)
        self.target_panel.set_palette(palette)
        self.preview_panel.set_palette(palette)
        self.export_bar.set_palette(palette)

    @property
    def layout_mode(self) -> str:
        return self._layout_mode

    def set_layout(self, mode: str) -> None:
        if mode not in LAYOUTS or mode == self._layout_mode:
            return
        self._layout_mode = mode
        self._settings.set_value(KEY_LAYOUT, mode)
        self._rebuild_splitter()
        panel_transition(self.preview_panel)

    def set_panel_visible(self, which: str, visible: bool) -> None:
        widget = {"source": self.source_panel, "preview": self.preview_panel}.get(which)
        if widget is None or widget.isVisibleTo(self) == visible:
            return
        widget.setVisible(visible)
        panel_transition(widget if visible else self.target_panel)
        if self._splitter is not None:
            if visible:
                self._splitter.setSizes(self._sizes.get(self._layout_mode) or DEFAULT_SIZES[self._layout_mode])
                if which == "source" and self._inner_splitter is not None:
                    self._inner_splitter.setSizes(self._sizes.get("bottom_inner") or DEFAULT_SIZES["bottom_inner"])
            self._splitter.refresh()
        # A not-yet-shown tab can cache the bottom preview's height after it is
        # hidden. Recalculate before the window restores a saved client size.
        self._layout.invalidate()
        self.updateGeometry()

    def refresh_views(self, *, invalidate_temporary: bool = False) -> None:
        self.target_panel.refresh()
        self.export_bar.refresh_from_session(invalidate_temporary=invalidate_temporary)
        node = self.target_panel.current_node()
        # 根节点不是可预览对象；撤销 / 重建后索引可能回落到根，此时清空预览
        self.preview_panel.show_node(node if node is not None and node.parent is not None else None)

    # ---- 内部：布局 -------------------------------------------------
    def _rebuild_splitter(self) -> None:
        if self._splitter is not None:
            self._layout.removeWidget(self._splitter)
            self._splitter.setParent(None)
            self._splitter.deleteLater()
        self._inner_splitter = None

        if self._layout_mode == LAYOUT_BOTTOM:
            outer = QSplitter(Qt.Orientation.Vertical)
            inner = QSplitter(Qt.Orientation.Horizontal)
            inner.addWidget(self.source_panel)
            inner.addWidget(self.target_panel)
            inner.setStretchFactor(0, 1)
            inner.setStretchFactor(1, 1)
            inner.setChildrenCollapsible(False)
            inner.setSizes(self._sizes.get("bottom_inner") or DEFAULT_SIZES["bottom_inner"])
            inner.splitterMoved.connect(self._on_inner_splitter_moved)
            self._inner_splitter = inner
            outer.addWidget(inner)
            outer.addWidget(self.preview_panel)
            outer.setStretchFactor(0, 3)
            outer.setStretchFactor(1, 1)
        else:
            outer = QSplitter(Qt.Orientation.Horizontal)
            outer.addWidget(self.source_panel)
            outer.addWidget(self.target_panel)
            outer.addWidget(self.preview_panel)
            for index in range(3):
                outer.setStretchFactor(index, 1)

        outer.setChildrenCollapsible(False)
        self._splitter = outer
        # The workspace takes the extra height above the wrapping export controls.
        self._layout.insertWidget(0, outer, 1)
        saved = self._sizes.get(self._layout_mode) or DEFAULT_SIZES[self._layout_mode]
        if len(saved) == outer.count():
            outer.setSizes(saved)
        outer.splitterMoved.connect(self._on_splitter_moved)

    def _on_splitter_moved(self, *_args) -> None:
        if self.preview_panel.isHidden() or (
            self._layout_mode == LAYOUT_COLUMNS and self.source_panel.isHidden()
        ):
            return
        self._sizes[self._layout_mode] = self._splitter.sizes()
        self._settings.set_value(KEY_LAYOUT_SIZES, _format_sizes(self._sizes))

    def _on_inner_splitter_moved(self, *_args) -> None:
        if self._inner_splitter is None or self.source_panel.isHidden():
            return
        self._sizes["bottom_inner"] = self._inner_splitter.sizes()
        self._settings.set_value(KEY_LAYOUT_SIZES, _format_sizes(self._sizes))

    def persist_layout(self) -> None:
        """保存当前实际分割比例；窗口缩放也可能改变它，不能只依赖拖动信号。"""
        # 隐藏面板会让 QSplitter 报告 0；保留隐藏前的比例，重新显示时才能复原。
        if self._splitter is not None and not self.preview_panel.isHidden() and not (
            self._layout_mode == LAYOUT_COLUMNS and self.source_panel.isHidden()
        ):
            self._sizes[self._layout_mode] = self._splitter.sizes()
        if self._inner_splitter is not None and not self.source_panel.isHidden():
            self._sizes["bottom_inner"] = self._inner_splitter.sizes()
        self._settings.set_value(KEY_LAYOUT_SIZES, _format_sizes(self._sizes))

    # ---- 内部：联动 -------------------------------------------------
    def _on_session_changed(self) -> None:
        self.refresh_views(invalidate_temporary=True)
        self._update_label()
        self.changed.emit(self)

    def _locate_in_source(self, node) -> None:
        ref = node.source
        if ref is None or not ref.source_id:
            return
        self.source_panel.focus_entry(ref.source_id, ref.entry_path or "")

    def _reveal_target(self, node):
        panel = self.target_panel
        panel.reload_now()
        index = panel.model.index_for_node(node)
        panel.view.setCurrentIndex(index)
        panel.view.scrollTo(index)
        panel.view.setFocus()

    @property
    def dirty(self):
        return self.session.has_content and (
            self._exported_revision is not self.session.undo.revision
            or self._exported_draft != self.export_bar.draft_signature()
        )

    def _update_label(self):
        tabs = self.window().centralWidget() if isinstance(self.window(), MainWindow) else None
        if tabs is None:
            return
        index = tabs.indexOf(self)
        if index >= 0:
            name = self.session.name
            tabs.setTabText(index, name + (" *" if self.dirty else ""))
            tabs.setTabToolTip(index, name + "\n" + str(self.export_bar.target_path()))

    def _run_export(self, options) -> None:
        draft = self.export_bar.draft_signature()
        if run_export_dialog(self.window(), self.session, options) is not None:
            if options.revision_valid and not options.revision_valid():
                return
            self._exported_revision, self._exported_draft = self.session.undo.revision, draft
            self._update_label()
            self.changed.emit(self)

    def _run_temporary_export(self) -> None:
        candidate: Path | None = None
        try:
            candidate = self.session.create_temporary_output(self.export_bar.output_filename())
            result = run_export_dialog(
                self.window(),
                self.session,
                self.export_bar.build_options(candidate),
                show_success=False,
            )
            if result is None:
                delivery_log.observe("generation.no_output_result", candidate)
                self.session.discard_temporary_output(candidate)
                return
            self.session.commit_temporary_archive(result.output_path)
        except (OSError, ValueError) as exc:
            delivery_log.event("generation.failed", candidate,
                               error=error_codes(exc) if isinstance(exc, OSError) else {"status": "validation_failed"})
            if candidate is not None:
                self.session.discard_temporary_output(candidate)
            QMessageBox.warning(self.window(), tr("临时包生成失败"), tr("无法保存临时压缩包：\n{0}", exc))
            return
        self.export_bar.set_temporary_archive(result.output_path)
        self.export_bar._temporary_card.inputs = getattr(result, "inputs", None)


class _SessionStatusBar(QStatusBar):
    def sizeHint(self) -> QSize:  # noqa: N802 - Qt API
        hint = super().sizeHint()
        if isinstance(self.parentWidget(), QTabWidget):
            # The corner uses the preferred width. The toolbar needs a shrinkable minimum.
            hint.setWidth(self.maximumWidth())
        return hint


class MainWindow(QMainWindow):
    """应用主窗口。"""

    def __init__(self, settings: Settings | None = None, theme: ThemeService | None = None, parent=None,
                 *, recovery=False, recovery_dir=None) -> None:
        super().__init__(parent)
        register_fonts()
        self.setWindowTitle("ZipMerge")
        icon = QIcon(str(asset_path("icons", "ZipMerge.ico")))
        if not icon.isNull():
            self.setWindowIcon(icon)

        self.settings = settings or Settings()
        self._preview_volume = PreviewVolume(self.settings, self)
        self.theme = theme or ThemeService(self)
        self.theme.restore(self.settings)
        self._temp_root = self.settings.value(KEY_TEMP_ROOT, "") or default_root()
        self._panel_visible = {
            "source": self.settings.value(KEY_SOURCE_PANEL_VISIBLE, True, type=bool),
            "preview": self.settings.value(KEY_PREVIEW_PANEL_VISIBLE, True, type=bool),
        }

        self.recovery = SessionRecovery(self, recovery_dir) if recovery else None
        self._session_number = 0
        self._tabs = QTabWidget(self)
        self._tabs.setObjectName("sessions")
        self._tabs.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        # 不用 documentMode：它会让标签栏与工具栏贴在同一行高度里，标签被动作栏压住（PLAN 7.7 界面 3）
        self._tabs.tabBar().setObjectName("sessionTabs")
        self._tabs.setTabBarAutoHide(True)
        self._tabs.setTabsClosable(True)
        self._tabs.setMovable(True)
        self.setCentralWidget(self._tabs)
        # 从资源管理器把压缩包拖到窗口任意位置都能加进来（PLAN 7.7 问题 1）
        self.setAcceptDrops(True)

        self._status_label = QLabel("")
        self._status_label.setProperty("variant", "caption")
        self._session_status = _SessionStatusBar()
        self._session_status.setObjectName("sessionStatus")
        self._session_status.setSizeGripEnabled(False)
        self._session_status.setContentsMargins(0, 0, COMFORTABLE.space_md, 0)
        self._session_status.addWidget(self._status_label)
        self._session_status.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._session_status.messageChanged.connect(self._size_session_status)
        self._session_status.messageChanged.connect(self._show_task_status)

        self._source_focus = False
        self._text_focus = False
        self._build_actions()
        self.shortcuts = WorkspaceBindings(self)
        self._menu_bar = CaptionMenuBar(self.theme, self)
        self._build_menus()
        self._build_caption()
        self._build_toolbar()
        QApplication.instance().focusChanged.connect(self._focus_changed)
        QApplication.clipboard().dataChanged.connect(self._sync_edit_actions)

        self._tabs.tabCloseRequested.connect(self._close_tab)
        self._tabs.currentChanged.connect(self._on_tab_changed)
        self.theme.changed.connect(self._apply_theme)
        self.theme.metrics_changed.connect(self._apply_theme)
        self.theme.mode_changed.connect(self._commit_mode)

        self._apply_theme()
        self.new_tab()
        # 中央工作区创建后再恢复；过早恢复会被首个标签的 sizeHint 覆盖。
        if self._caption is not None:
            self.winId()  # Establish the extended native frame before sizing the client.
        self.resize(1180, 720)
        self._restore_window_geometry()

    # ---- 标签页 -----------------------------------------------------
    def current_tab(self) -> WorkspaceTab | None:
        widget = self._tabs.currentWidget()
        return widget if isinstance(widget, WorkspaceTab) else None

    # ---- 拖入压缩包 -------------------------------------------------
    def dragEnterEvent(self, event) -> None:  # noqa: N802 - Qt 命名
        if is_internal_drag(event.mimeData()):
            event.ignore()
            return
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
            drop_feedback(self._tabs, True)
            return
        super().dragEnterEvent(event)

    def dragMoveEvent(self, event) -> None:  # noqa: N802 - Qt 命名
        if is_internal_drag(event.mimeData()):
            event.ignore()
            return
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
            return
        super().dragMoveEvent(event)

    def dragLeaveEvent(self, event):  # noqa: N802
        drop_feedback(self._tabs, False)
        super().dragLeaveEvent(event)

    def dropEvent(self, event) -> None:  # noqa: N802 - Qt 命名
        drop_feedback(self._tabs, False)
        if is_internal_drag(event.mimeData()):
            event.ignore()
            return
        tab = self.current_tab()
        if tab is None or not event.mimeData().hasUrls():
            super().dropEvent(event)
            return
        paths = [url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile()]
        if not paths:
            super().dropEvent(event)
            return
        tab.source_panel.add_archives(paths)
        event.acceptProposedAction()

    def new_tab(self, *, session=None, recovery_key=None) -> WorkspaceTab:
        self._session_number += 1
        name = tr("会话 {0}", self._session_number)
        session = session or MergeSession(name=name, temp_root=self._temp_root)
        tab = WorkspaceTab(session, self.settings, self, volume=self._preview_volume)
        self.shortcuts.apply_tab(tab)
        # 新标签在首次应用主题后创建，需要显式同步当前调色板。
        tab.set_palette(self.theme.palette())
        tab.source_panel.bind_extract_action(self.act_extract)
        tab.source_panel.selection_changed.connect(self._sync_actions)
        tab.target_panel.actions_changed.connect(self._sync_edit_actions)
        tab.target_panel.cleanup_result.connect(lambda message: self.statusBar().showMessage(message, 5000))
        tab.changed.connect(self._on_tab_changed)
        index = self._tabs.addTab(tab, name)
        tab._update_label()
        tab.export_bar.templates_changed.connect(self._sync_templates)
        close = self._tabs.tabBar().tabButton(index, QTabBar.ButtonPosition.RightSide)
        if close is not None:
            close.setMinimumWidth(COMFORTABLE.session_close_width)
        self._tabs.setCurrentWidget(tab)
        self._apply_panel_visibility(tab)
        if self.recovery:
            self.recovery.attach(tab, recovery_key)
        self._sync_actions()
        return tab

    def _workspaces(self):
        return [self._tabs.widget(i) for i in range(self._tabs.count())]

    def active_session_dirs(self):
        return {tab.session.temp_dir for tab in self._workspaces()}

    def _sync_templates(self):
        sender = self.sender()
        for tab in self._workspaces():
            if tab.export_bar is not sender:
                tab.export_bar.refresh_library()

    def _close_choice(self, pending):
        box = QMessageBox(QMessageBox.Icon.Warning, tr("尚未导出"),
                          tr("以下会话有未导出的修改。关闭前导出吗？"), parent=self)
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.setInformativeText("\n".join(tab.session.name for tab in pending))
        box.setDetailedText("\n".join(str(tab.export_bar.target_path()) for tab in pending))
        export = box.addButton(tr("导出"), QMessageBox.ButtonRole.AcceptRole)
        discard = box.addButton(tr("放弃修改"), QMessageBox.ButtonRole.DestructiveRole)
        cancel = box.addButton(tr("取消"), QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(cancel)
        box.setEscapeButton(cancel)
        box.exec()
        if box.clickedButton() is export:
            return "export"
        return "discard" if box.clickedButton() is discard else "cancel"

    def _confirm_close(self, tabs):
        pending = [tab for tab in tabs if tab.dirty]
        if not pending:
            return True
        choice = self._close_choice(pending)
        if choice != "export":
            return choice == "discard"
        for tab in pending:
            self._tabs.setCurrentWidget(tab)
            tab.export_bar.request_export()
            if tab.dirty:
                return False
        return not any(tab.dirty for tab in tabs)

    def _close_tab(self, index: int) -> None:
        tab = self._tabs.widget(index)
        if tab is None or not self._confirm_close([tab]):
            return
        if self.recovery:
            self.recovery.finish(tab)
        self._tabs.removeTab(self._tabs.indexOf(tab))
        if isinstance(tab, WorkspaceTab):
            tab.session.on_change = None
            tab.session.on_undo_change = None
            tab.session.stop_import_scans()
            tab.export_bar.stop_estimate()
            tab.preview_panel.shutdown()
            tab.session.clear_temporary_archives()
            if self._clean_on_close():
                tab.session.close()
        tab.deleteLater()
        if self._tabs.count() == 0:
            self.new_tab()
        self._sync_actions()

    def _clean_on_close(self) -> bool:
        """是否在关闭标签页时清理该会话的临时文件（PLAN 8.6，设置页可关）。"""
        return self.settings.value(
            KEY_TEMP_CLEAN_ON_CLOSE,
            DEFAULT_CLEAN_ON_CLOSE,
            type=bool,
        )

    def _on_tab_changed(self, *_args) -> None:
        if self.sender() is self._tabs:
            self._source_focus = self._text_focus = False
            self._focus_changed(None, QApplication.focusWidget())
        self._sync_actions()

    def _apply_panel_visibility(self, tab: WorkspaceTab) -> None:
        for which, visible in self._panel_visible.items():
            tab.set_panel_visible(which, visible)

    # ---- 动作 -------------------------------------------------------
    def _build_actions(self) -> None:
        self.act_add = QAction(tr("添加压缩包…"), self)
        self.act_add.triggered.connect(self._action_add)

        self.act_extract = QAction(tr("解压所选到…"), self)
        self.act_extract.triggered.connect(self._action_extract)

        self.act_export = QAction(tr("导出…"), self)
        self.act_export.triggered.connect(self._action_export)

        self.act_new_tab = QAction(tr("新建标签页"), self)
        self.act_new_tab.triggered.connect(lambda: self.new_tab())

        self.act_close_tab = QAction(tr("关闭标签页"), self)
        self.act_close_tab.triggered.connect(self._action_close_tab)

        self.act_quit = QAction(tr("退出"), self)
        self.act_quit.triggered.connect(self.close)

        self.act_settings = QAction(tr("设置…"), self)
        self.act_settings.triggered.connect(lambda: self._open_settings())

        self.act_undo = QAction(tr("撤销"), self)
        self.act_undo.triggered.connect(self._action_undo)

        self.act_redo = QAction(tr("重做"), self)
        self.act_redo.triggered.connect(self._action_redo)

        self.act_cut = QAction(tr("剪切"), self)
        self.act_cut.triggered.connect(lambda: self._with_tab(lambda t: t.target_panel.cut_selected()))

        self.act_copy = QAction(tr("复制"), self)
        self.act_copy.setShortcutContext(Qt.ShortcutContext.WidgetShortcut)
        self.act_copy.triggered.connect(lambda: self._with_tab(
            lambda t: t.source_panel.copy_selected() if self._source_focus else t.target_panel.copy_selected()))

        self.act_paste = QAction(tr("粘贴"), self)
        self.act_paste.setShortcutContext(Qt.ShortcutContext.WidgetShortcut)
        self.act_paste.triggered.connect(lambda: self._with_tab(lambda t: t.target_panel.paste()))

        # 删除 / 重命名 的快捷键由目标树面板自身处理，菜单项不重复绑定，避免快捷键冲突
        self.act_delete = QAction(tr("删除"), self)
        self.act_delete.triggered.connect(lambda: self._with_tab(lambda t: t.target_panel.delete_selected()))

        self.act_rename = QAction(tr("重命名"), self)
        self.act_rename.triggered.connect(lambda: self._with_tab(lambda t: t.target_panel.rename_current()))

        self.act_new_folder = QAction(tr("新建文件夹"), self)
        self.act_new_folder.triggered.connect(lambda: self._with_tab(lambda t: t.target_panel.new_folder()))

        self.act_flatten = QAction(tr("摊平到当前目录"), self)
        self.act_flatten.triggered.connect(
            lambda: self._with_tab(lambda t: t.target_panel.flatten_current(0))
        )

        self.act_flatten_depth = QAction(tr("摊平到指定层数…"), self)
        self.act_flatten_depth.triggered.connect(
            lambda: self._with_tab(lambda t: t.target_panel.prompt_flatten_depth())
        )

        self.act_locate = QAction(tr("在源包中定位"), self)
        self.act_locate.triggered.connect(lambda: self._with_tab(lambda t: t.target_panel.locate_current()))

        # 视图：布局（全局偏好）与面板显隐
        self._layout_group = QActionGroup(self)
        self._layout_group.setExclusive(True)
        self._layout_actions: dict[str, QAction] = {}
        current_layout = str(self.settings.value(KEY_LAYOUT, LAYOUT_COLUMNS) or LAYOUT_COLUMNS)
        for mode in LAYOUTS:
            action = QAction(tr(LAYOUT_LABELS[mode]), self)
            action.setCheckable(True)
            action.setChecked(mode == current_layout)
            action.triggered.connect(lambda _checked=False, m=mode: self._set_layout(m))
            self._layout_group.addAction(action)
            self._layout_actions[mode] = action

        # 工具栏只提供一个布局切换入口；两套预设的明确选择仍保留在「视图」菜单。
        self.act_toggle_layout = QAction(tr("切换布局"), self)
        self.act_toggle_layout.triggered.connect(self._toggle_layout)
        self._sync_layout_toggle_action(current_layout)

        self.act_show_source = QAction(tr("源包面板"), self)
        self.act_show_source.setCheckable(True)
        self.act_show_source.setChecked(self._panel_visible["source"])
        self.act_show_source.triggered.connect(lambda checked: self._toggle_panel("source", checked))

        self.act_show_preview = QAction(tr("预览面板"), self)
        self.act_show_preview.setCheckable(True)
        self.act_show_preview.setChecked(self._panel_visible["preview"])
        self.act_show_preview.triggered.connect(lambda checked: self._toggle_panel("preview", checked))

        # 主题
        self._mode_group = QActionGroup(self)
        self._mode_group.setExclusive(True)
        self._mode_actions: dict[str, QAction] = {}
        for mode in THEME_MODES:
            action = QAction(tr(MODE_LABELS.get(mode, mode)), self)
            action.setCheckable(True)
            action.setChecked(mode == self.theme.mode_preference)
            action.triggered.connect(lambda _checked=False, m=mode: self.theme.set_mode(m))
            self._mode_group.addAction(action)
            self._mode_actions[mode] = action

    def menuBar(self) -> QMenuBar:  # noqa: N802 - public QMainWindow API
        return self._menu_bar

    def _add_caption_menu(self, title: str):
        # CJK translations carry an explicit Latin access key in parentheses.
        # Keep it as a shortcut without printing the suffix in the caption.
        text, suffix, key = title.rpartition("(&")
        if not suffix or len(key) != 2 or key[-1] != ")":
            return self._menu_bar.add_popup(title)
        menu = self._menu_bar.add_popup(text.rstrip())
        shortcut = QShortcut(QKeySequence.mnemonic(title), self)

        def open_menu():
            action = menu.menuAction()
            self._menu_bar.setActiveAction(action)
            menu.setActiveAction(next((item for item in menu.actions() if item.isEnabled() and not item.isSeparator()), None))

        shortcut.activated.connect(open_menu)
        return menu

    def _build_menus(self) -> None:
        file_menu = self._add_caption_menu(tr("文件(&F)"))
        file_menu.addAction(self.act_add)
        file_menu.addAction(self.act_extract)
        file_menu.addAction(self.act_export)
        file_menu.addSeparator()
        file_menu.addAction(self.act_new_tab)
        file_menu.addAction(self.act_close_tab)
        file_menu.addSeparator()
        file_menu.addAction(self.act_settings)
        file_menu.addSeparator()
        file_menu.addAction(self.act_quit)

        edit_menu = self._add_caption_menu(tr("编辑(&E)"))
        edit_menu.aboutToShow.connect(self._sync_edit_actions)
        edit_menu.addAction(self.act_undo)
        edit_menu.addAction(self.act_redo)
        edit_menu.addSeparator()
        edit_menu.addAction(self.act_cut)
        edit_menu.addAction(self.act_copy)
        edit_menu.addAction(self.act_paste)
        edit_menu.addAction(self.act_delete)
        edit_menu.addSeparator()
        edit_menu.addAction(self.act_new_folder)
        edit_menu.addAction(self.act_rename)
        edit_menu.addSeparator()
        edit_menu.addAction(self.act_flatten)
        edit_menu.addAction(self.act_flatten_depth)
        edit_menu.addAction(self.act_locate)

        view_menu = self._add_caption_menu(tr("视图(&V)"))
        for mode in LAYOUTS:
            view_menu.addAction(self._layout_actions[mode])
        view_menu.addSeparator()
        view_menu.addAction(self.act_show_source)
        view_menu.addAction(self.act_show_preview)
        view_menu.addSeparator()
        theme_menu = self._menu_bar.add_popup(tr("主题"), view_menu)
        for mode in THEME_MODES:
            theme_menu.addAction(self._mode_actions[mode])

        help_menu = self._add_caption_menu(tr("帮助(&H)"))
        self.updates = UpdateChecker(self)
        self._install_snapshot = None
        self._closing_for_update = False
        self.updates.install_requested.connect(self._request_install)
        self.updates.install_verified.connect(self._finish_install)
        self.updates.state_changed.connect(self._update_state_changed)
        help_menu.addAction(tr("使用说明"), lambda: self._open_settings("guide"))
        help_menu.addAction(tr("快捷键"), lambda: self._open_settings("shortcuts"))
        help_menu.addAction(tr("问题反馈"), lambda: self._open_settings("feedback"))
        help_menu.addAction(tr("导出临时包诊断日志…"), self._export_delivery_log)
        help_menu.addSeparator()
        self.updates.add_menu(help_menu)
        help_menu.addAction(tr("更新记录"), lambda: self._open_settings("updates"))
        help_menu.addSeparator()
        about = QAction(tr("关于 ZipMerge"), self)
        about.triggered.connect(self._show_about)
        help_menu.addAction(about)

    def _build_toolbar(self) -> None:
        toolbar = QToolBar(tr("主工具栏"), self)
        toolbar.setObjectName("mainToolBar")
        toolbar.setMovable(False)
        toolbar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        leading_inset, trailing_inset = QWidget(toolbar), QWidget(toolbar)
        for inset in (leading_inset, trailing_inset):
            inset.setFixedWidth(COMFORTABLE.toolbar_inset - COMFORTABLE.space_sm)
        toolbar.addWidget(leading_inset)
        toolbar.addAction(self.act_add)
        toolbar.addAction(self.act_extract)
        toolbar.addAction(self.act_export)
        # 布局切换放在动作栏最右侧：弹性空白把它顶到尾部（PLAN 6.6）
        spacer = QWidget(toolbar)
        spacer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self._toolbar_status_layout = QHBoxLayout(spacer)
        self._toolbar_status_layout.setContentsMargins(0, 0, 0, 0)
        self._toolbar_status_layout.setSpacing(0)
        self._toolbar_status_layout.addStretch()
        self._toolbar_status_layout.addWidget(self._session_status, 1, Qt.AlignmentFlag.AlignVCenter)
        toolbar.addWidget(spacer)
        toolbar.addAction(self.act_toggle_layout)
        toolbar.addWidget(trailing_inset)
        self.addToolBar(toolbar)
        self._toolbar = toolbar

    def _build_caption(self) -> None:
        m = COMFORTABLE
        row = CaptionRow(self)
        row.setMinimumHeight(m.caption_height)
        self._caption_controls = QHBoxLayout(row)
        self._caption_controls.setContentsMargins(0, 0, 0, 0)
        self._caption_controls.setSpacing(0)
        bar = self._menu_bar
        bar.setFont(ui_font(self.theme.metrics().font_body, QFont.Weight.Medium))
        bar.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self._caption_controls.addWidget(bar, 0, Qt.AlignmentFlag.AlignVCenter)
        self._history_buttons = []
        for action in (self.act_undo, self.act_redo):
            button = QToolButton(row)
            button.setProperty("role", "captionHistory")
            button.setDefaultAction(action)
            button.setAccessibleName(action.text())
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
            button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            button.setFixedSize(m.history_button_width, m.history_button_height)
            button.setIconSize(QSize(m.icon_md, m.icon_md))
            self._caption_controls.addWidget(button, 0, Qt.AlignmentFlag.AlignVCenter)
            self._history_buttons.append(button)
        self._caption_controls.addStretch()

        self.update_button = UpdateButton(self.updates, self.theme)
        self._caption_controls.addWidget(self.update_button, 0, Qt.AlignmentFlag.AlignVCenter)
        self.settings_button = QToolButton()
        self.settings_button.setObjectName("titleSettings")
        self.settings_button.setDefaultAction(self.act_settings)
        self.settings_button.setToolTip(tr("设置"))
        self.settings_button.setAccessibleName(tr("设置"))
        self.settings_button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.settings_button.setIconSize(QSize(m.icon_sm, m.icon_sm))
        self.settings_button.setFixedSize(m.caption_button_width, m.caption_button_height)
        self._caption_controls.addWidget(self.settings_button, 0, Qt.AlignmentFlag.AlignTop)
        self.setMenuWidget(row)
        self._caption = WindowsCaption.attach(self, row, (bar, *self._history_buttons, self.update_button, self.settings_button))
        if self._caption is not None:
            self._caption_controls.setContentsMargins(0, 0, 3 * m.caption_button_width, 0)

    def statusBar(self) -> QStatusBar:  # noqa: N802 - Qt API
        """Expose the same status API with or without a tab strip."""
        return self._session_status

    def _show_task_status(self, message):
        if message and self._session_status.isVisible() and not self._session_status.graphicsEffect():
            fade_in(self._session_status, COMFORTABLE.duration_toast)

    def _size_session_status(self, *_args) -> None:
        text = self._session_status.currentMessage() or self._status_label.text()
        self._session_status.setToolTip(text)
        width = self._session_status.fontMetrics().horizontalAdvance(text) + COMFORTABLE.space_xl
        width = min(width, self.width() // 2)
        self._session_status.setMaximumWidth(width)

    def _place_session_status(self) -> None:
        # Qt collapses corner widgets along with an auto-hidden tab bar.
        multi = self._tabs.count() > 1
        if multi == (self._tabs.cornerWidget() is self._session_status):
            return
        if multi:
            self._tabs.setCornerWidget(self._session_status)
        else:
            self._tabs.setCornerWidget(None)
            self._toolbar_status_layout.addWidget(self._session_status, 1, Qt.AlignmentFlag.AlignVCenter)
        self._session_status.show()

    # ---- 动作实现 ---------------------------------------------------
    def _with_tab(self, callback) -> None:
        tab = self.current_tab()
        if tab is not None:
            callback(tab)

    def _action_add(self) -> None:
        self._with_tab(lambda tab: tab.source_panel.prompt_add())

    def _action_extract(self) -> None:
        self._with_tab(lambda tab: tab.source_panel.prompt_extract())

    def _action_export(self) -> None:
        self._with_tab(lambda tab: tab.export_bar.request_export())

    def _action_close_tab(self) -> None:
        index = self._tabs.currentIndex()
        if index >= 0:
            self._close_tab(index)

    def _action_undo(self) -> None:
        tab = self.current_tab()
        if tab is not None:
            tab.session.undo.undo()

    def _action_redo(self) -> None:
        tab = self.current_tab()
        if tab is not None:
            tab.session.undo.redo()

    def _set_layout(self, mode: str) -> None:
        if mode not in LAYOUTS:
            return
        self.settings.set_value(KEY_LAYOUT, mode)
        for index in range(self._tabs.count()):
            tab = self._tabs.widget(index)
            if isinstance(tab, WorkspaceTab):
                tab.set_layout(mode)
        if mode in self._layout_actions:
            self._layout_actions[mode].setChecked(True)
        self._sync_layout_toggle_action(mode)

    def _toggle_layout(self) -> None:
        tab = self.current_tab()
        current = tab.layout_mode if tab is not None else str(
            self.settings.value(KEY_LAYOUT, LAYOUT_COLUMNS) or LAYOUT_COLUMNS
        )
        target = LAYOUT_BOTTOM if current == LAYOUT_COLUMNS else LAYOUT_COLUMNS
        self._set_layout(target)

    def _sync_layout_toggle_action(self, current: str) -> None:
        if current not in LAYOUTS:
            current = LAYOUT_COLUMNS
        target = LAYOUT_BOTTOM if current == LAYOUT_COLUMNS else LAYOUT_COLUMNS
        hint = tr("当前：{0}；点击切换到：{1}", tr(LAYOUT_LABELS[current]), tr(LAYOUT_LABELS[target]))
        self.act_toggle_layout.setToolTip(hint)
        self.act_toggle_layout.setStatusTip(hint)

    def _toggle_panel(self, which: str, visible: bool) -> None:
        if not visible:
            tab = self.current_tab()
            if tab is not None:
                tab.persist_layout()
        self._panel_visible[which] = visible
        key = {
            "source": KEY_SOURCE_PANEL_VISIBLE,
            "preview": KEY_PREVIEW_PANEL_VISIBLE,
        }.get(which)
        if key is not None:
            self.settings.set_value(key, visible)
        # 菜单项与工具栏按钮是同一动作的不同呈现，显隐后把勾选状态对齐
        action = {"source": self.act_show_source, "preview": self.act_show_preview}.get(which)
        if action is not None and action.isChecked() != visible:
            action.setChecked(visible)
        for index in range(self._tabs.count()):
            tab = self._tabs.widget(index)
            if isinstance(tab, WorkspaceTab):
                tab.set_panel_visible(which, visible)

    def _focus_changed(self, old, current):
        tab = self.current_tab()
        if tab is None or current is None or not tab.isAncestorOf(current):
            return
        self._text_focus = isinstance(current, (QLineEdit, QTextEdit, QPlainTextEdit))
        self._source_focus = current is tab.source_panel.view or tab.source_panel.isAncestorOf(current)
        self._sync_edit_actions()

    def _sync_edit_actions(self):
        tab = self.current_tab()
        if tab is None:
            return
        target = tab.target_panel
        source = self._source_focus
        editing_tree = not source and not self._text_focus
        selected = editing_tree and target.view.selectionModel().hasSelection()
        directory = editing_tree and target.can_flatten()
        self.act_copy.setEnabled(tab.source_panel.view.selectionModel().hasSelection() if source else selected)
        self.act_cut.setEnabled(selected)
        self.act_delete.setEnabled(selected)
        self.act_rename.setEnabled(editing_tree and target.can_rename())
        self.act_paste.setEnabled(editing_tree and target._can_paste())
        self.act_flatten.setEnabled(directory)
        self.act_flatten_depth.setEnabled(directory)
        self.act_locate.setEnabled(editing_tree and target.can_locate())

    def _sync_actions(self) -> None:
        tab = self.current_tab()
        has_tab = tab is not None
        for action in (
            self.act_add, self.act_close_tab, self.act_cut, self.act_copy,
            self.act_paste, self.act_delete, self.act_rename, self.act_new_folder,
            self.act_flatten, self.act_flatten_depth, self.act_locate,
        ):
            action.setEnabled(has_tab)
        self.act_export.setEnabled(has_tab and tab.session.has_content)
        self._highlight_add(has_tab and not tab.session.sources and not tab.session.has_content)
        if has_tab:
            self._sync_edit_actions()
            undo = tab.session.undo
            self.act_extract.setEnabled(bool(tab.source_panel.selected_extraction_selections()))
            self.act_undo.setEnabled(undo.can_undo)
            self.act_redo.setEnabled(undo.can_redo)
            self.act_undo.setText(tr("撤销 {0}", tr(undo.undo_label)) if undo.undo_label else tr("撤销"))
            self.act_redo.setText(tr("重做 {0}", tr(undo.redo_label)) if undo.redo_label else tr("重做"))
            self._update_status(tab)
        else:
            self.act_extract.setEnabled(False)
            self.act_undo.setEnabled(False)
            self.act_redo.setEnabled(False)
            self._status_label.setText("")

    def _highlight_add(self, highlight: bool, *, force=False):
        button = self._toolbar.widgetForAction(self.act_add)
        if not force and button.property("emptySession") == highlight:
            return
        button.setProperty("emptySession", highlight)
        button.style().unpolish(button)
        button.style().polish(button)
        palette = self.theme.palette()
        color = palette.on_accent if highlight else palette.text_secondary
        self.act_add.setIcon(design_icon("folder_open", self.theme.metrics().icon_md, color))

    def _update_status(self, tab: WorkspaceTab) -> None:
        self._place_session_status()
        self._status_label.setText(tr("{0} 个源包", len(tab.session.sources)))
        self._size_session_status()

    # ---- 主题与窗口 -------------------------------------------------
    def _restore_window_geometry(self) -> None:
        """恢复位置、大小及最大化状态；无效或旧配置沿用默认尺寸。"""
        geometry = self.settings.value(KEY_WINDOW_GEOMETRY)
        if not geometry:
            return
        try:
            self.restoreGeometry(geometry)
        except (TypeError, ValueError):
            # 用户配置可能被手工修改或来自不兼容版本，启动不能因此失败。
            return

    def _save_window_layout(self) -> None:
        """以用户关闭时看到的活动工作区为准保存窗口和布局。"""
        tab = self.current_tab()
        if tab is not None:
            tab.persist_layout()
        self.settings.set_value(KEY_WINDOW_GEOMETRY, self.saveGeometry())
        self.settings.set_value(KEY_SOURCE_PANEL_VISIBLE, self._panel_visible["source"])
        self.settings.set_value(KEY_PREVIEW_PANEL_VISIBLE, self._panel_visible["preview"])
        self.settings.sync()

    def _commit_mode(self, mode: str) -> None:
        self.settings.set_value(KEY_THEME_MODE, mode)
        # A settings preview may already have applied this palette.
        self._mode_actions[mode].setChecked(True)

    def _apply_theme(self, *_args) -> None:
        stylesheet = self.theme.stylesheet() if self.theme.application is None else ""
        if self.styleSheet() != stylesheet:
            self.setStyleSheet(stylesheet)
        palette = self.theme.palette()
        for index in range(self._tabs.count()):
            tab = self._tabs.widget(index)
            if isinstance(tab, WorkspaceTab):
                tab.set_palette(palette)
        self._highlight_add(bool(self._toolbar.widgetForAction(self.act_add).property("emptySession")), force=True)
        for action, name in (
            (self.act_extract, "arrow_download"),
            (self.act_export, "export"),
            (self.act_new_tab, "add"),
            (self.act_close_tab, "dismiss"),
            (self.act_delete, "delete"),
            (self.act_rename, "rename"),
            (self.act_new_folder, "folder_add"),
            (self.act_cut, "cut"),
            (self.act_copy, "copy"),
            (self.act_paste, "clipboard_paste"),
            (self.act_locate, "search"),
            (self.act_toggle_layout, "layout_dynamic"),
        ):
            action.setIcon(design_icon(name, self.theme.metrics().icon_md, palette.text_secondary))
        for action, name in ((self.act_undo, "undo"), (self.act_redo, "redo")):
            action.setIcon(caption_icon(name, palette))
        self.act_settings.setIcon(settings_icon(palette.text_secondary))
        icon_size = self.theme.metrics().icon_md
        self._toolbar.setIconSize(QSize(icon_size, icon_size))
        self._toolbar.setMinimumHeight(COMFORTABLE.toolbar_height)
        self._toolbar.layout().setContentsMargins(0, 0, 0, 0)
        self._toolbar.layout().setSpacing(COMFORTABLE.space_sm)
        for action in (self.act_add, self.act_extract, self.act_export, self.act_toggle_layout):
            button = self._toolbar.widgetForAction(action)
            button.setFixedHeight(max(COMFORTABLE.caption_height, button.fontMetrics().height() + COMFORTABLE.space_sm))
        mode = self.theme.mode_preference
        if mode in self._mode_actions:
            self._mode_actions[mode].setChecked(True)
        if self.isVisible():
            self._apply_window_effects()

    def _apply_window_effects(self) -> None:
        apply_window_effects(
            int(self.winId()),
            dark=self.theme.effective_mode == DARK,
            backdrop=DWMSBT_MAINWINDOW,
            rounded=True,
        )
        if self._caption is not None:
            self._caption.apply(self.theme.palette().chrome)

    def diagnostic_archives(self):
        for index in range(self._tabs.count()):
            tab = self._tabs.widget(index)
            if isinstance(tab, WorkspaceTab) and tab.session.temporary_archive is not None:
                yield tab.session.temporary_archive

    def _export_delivery_log(self) -> None:
        from .settings_info import write_diagnostics
        destination, _ = QFileDialog.getSaveFileName(
            self, tr("导出临时包诊断日志"), "ZipMerge-delivery-log.json", "JSON (*.json)")
        if not destination:
            return
        try:
            write_diagnostics(destination, self.diagnostic_archives())
        except OSError as exc:
            QMessageBox.warning(self, tr("导出临时包诊断日志"), tr("无法保存诊断日志：{0}", exc))
            return
        self.statusBar().showMessage(tr("临时包诊断日志已保存"), 5000)

    def _show_about(self) -> None:
        self._open_settings("about")

    def _open_settings(self, page=None) -> None:
        from .settings_dialog import SettingsDialog

        dialog = SettingsDialog(self.settings, self.theme, temp_root=self._temp_root, parent=self, page=page)
        try:
            if dialog.exec() != SettingsDialog.DialogCode.Accepted:
                return
            dialog.apply()
        finally:
            dialog.deleteLater()
        self.shortcuts.reload()
        self._temp_root = Path(str(self.settings.value(KEY_TEMP_ROOT, "") or "") or default_root())
        layout = str(self.settings.value(KEY_LAYOUT, LAYOUT_COLUMNS) or LAYOUT_COLUMNS)
        for index in range(self._tabs.count()):
            tab = self._tabs.widget(index)
            if isinstance(tab, WorkspaceTab):
                tab.set_layout(layout)
                # Export defaults apply to newly opened sessions only.
                tab.preview_panel.reload_settings(self.settings)
                tab.refresh_views()
        if layout in self._layout_actions:
            self._layout_actions[layout].setChecked(True)
        self._sync_layout_toggle_action(layout)
        self._sync_actions()

    # ---- Qt 事件 ----------------------------------------------------
    def nativeEvent(self, event_type, message):  # noqa: N802
        caption = getattr(self, "_caption", None)
        if caption is not None:
            result = caption.handle(message)
            if result is not None:
                return result
        return super().nativeEvent(event_type, message)

    def event(self, event):
        if event.type() == QEvent.Type.StatusTip and hasattr(self, "_session_status"):
            self._session_status.showMessage(event.tip())
            return True
        result = super().event(event)
        if (event.type() == QEvent.Type.DevicePixelRatioChange and self.isVisible()
                and getattr(self, "_caption", None) is not None):
            self._apply_window_effects()
        return result

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        if hasattr(self, "_session_status"):
            self._size_session_status()
        if self.isVisible() and getattr(self, "_caption", None) is not None:
            self._caption.sync_button_bounds()

    def showEvent(self, event) -> None:  # noqa: N802 - Qt 命名
        super().showEvent(event)
        self._apply_window_effects()

    def _session_snapshot(self):
        return [(tab, tab.session.undo.revision, tab.export_bar.draft_signature()) for tab in self._workspaces()]

    def _request_install(self):
        modal = QApplication.activeModalWidget()
        if modal is not None:
            if not modal.property("settingsDialog"):
                return
            answer = QMessageBox.question(modal, tr("重启更新"), tr("安装将关闭程序，未保存的设置会丢失。继续吗？"),
                                          QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                          QMessageBox.StandardButton.No)
            if answer != QMessageBox.StandardButton.Yes:
                return
        if self._confirm_close(self._workspaces()):
            self._install_snapshot = (self._session_snapshot(), modal)
            self.updates.verify_for_install()

    def _update_state_changed(self):
        if self._install_snapshot is not None and self.updates.state == "failed":
            self._install_snapshot = None
            self.statusBar().showMessage(self.updates.status, 8000)

    def _finish_install(self):
        # A user or Explorer can still edit a session during the disk check.
        snapshot, self._install_snapshot = self._install_snapshot, None
        modal = QApplication.activeModalWidget()
        if snapshot != (self._session_snapshot(), modal):
            self.statusBar().showMessage(tr("工作区已变化，请重新确认更新。"), 8000)
            return
        if modal:
            modal.reject()
        self._closing_for_update = True
        if self.close():
            self.updates.launch_installer()
        self._closing_for_update = False

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt 命名
        if not self._closing_for_update and not self._confirm_close(self._workspaces()):
            event.ignore()
            return
        if self.recovery and not self.recovery.closed:
            for tab in self._workspaces():
                self.recovery.finish(tab)
            self.recovery.shutdown()
        self.updates.shutdown()
        self._save_window_layout()
        for index in range(self._tabs.count()):
            tab = self._tabs.widget(index)
            if isinstance(tab, WorkspaceTab):
                tab.session.on_change = None
                tab.session.on_undo_change = None
                tab.session.stop_import_scans()
                tab.export_bar.stop_estimate()
                tab.preview_panel.shutdown()
                tab.session.clear_temporary_archives()
                if self._clean_on_close():
                    tab.session.close()
        super().closeEvent(event)
