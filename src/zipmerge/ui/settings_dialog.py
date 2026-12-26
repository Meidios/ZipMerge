"""设置对话框：程序偏好、快捷键与帮助页面的统一入口（PLAN 7.8）。

偏好与快捷键由全局保存统一提交。手动检查更新、反馈和日志操作即时执行。

视觉全部走设计令牌（QSS 已覆盖 QDialog / QListWidget / QCheckBox /
QSpinBox / QComboBox），本文件不硬编码颜色与圆角，间距取自当前度量。
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from PySide6.QtCore import QEvent, QPoint, QProcess, QSize, Qt, QUrl
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QScrollArea,
    QSpinBox,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from zipmerge.i18n import tr
from ..platform.shell_integration import ShellStatus, ShellIntegration
from ..util.paths import ARCHIVE_SUFFIXES, normalize_suffix
from ..util.settings import (
    DEFAULT_CACHE_LIMIT,
    DEFAULT_CLEAN_ON_CLOSE,
    DEFAULT_EXTRACT_HERE_WRAP_FLAT,
    DEFAULT_IMAGE_PIXELS,
    DEFAULT_TEXT_LIMIT,
    DEFAULT_VIDEO_AUTO_LIMIT,
    KEY_EXTRACT_HERE_WRAP_FLAT,
    KEY_FONT_SCALE,
    KEY_INTEGRATION_ADD_TO_SESSION,
    KEY_INTEGRATION_OPEN_WITH,
    KEY_LAYOUT,
    KEY_SETTINGS_SIZE, KEY_SETTINGS_POSITION,
    KEY_LANGUAGE,
    KEY_OUTPUT_DIR,
    KEY_OUTPUT_DIR_AUTO,
    KEY_OUTPUT_FORMAT,
    KEY_OUTPUT_LEVEL,
    KEY_PREVIEW_CACHE_LIMIT,
    KEY_PREVIEW_IMAGE_PIXELS,
    KEY_PREVIEW_TEXT_LIMIT,
    KEY_PREVIEW_VIDEO_AUTO_LIMIT,
    KEY_REMEMBER_PASSWORD,
    KEY_TEMP_CLEAN_ON_CLOSE,
    KEY_TEMP_ROOT,
    KEY_THEME_MODE,
    KEY_UPDATE_AUTO, KEY_UPDATE_SOURCE,
    Settings,
)
from ..util.tempdir import clear_sessions, default_root, owned_sessions, session_root, session_usage
from . import fmt
from .language import LANGUAGES
from .design.caption import CaptionRow, WindowsCaption
from .design.icons import navigation_icon
from .design.dwm import set_dark_titlebar
from .design.settings_navigation import SettingsNavigation, SettingsTitle
from .design.widgets import ParagraphLabel, WrappingCheckBox, WrappingRow, available_screen_size
from .design import (
    FONT_SCALE_MAX,
    FONT_SCALE_MIN,
    FONT_SCALE_STEP,
    ThemeService,
    icon as design_icon,
    ui_family,
)
from .export_bar import DEFAULT_LEVEL, FORMATS, LEVELS
from .main_window import LAYOUTS, LAYOUT_LABELS, MODE_LABELS
from .settings_info import AboutPage, FeedbackPage, GuidePage, UpdatesPage
from .settings_shortcuts import ShortcutPage
from .shortcuts import load_bindings, save_bindings
from .update_checker import UpdateChecker

#: 关联格式勾选清单的列数
_FORMAT_COLUMNS = 4
_MODE_ORDER = ("system", "light", "dark")

#: 示例文件的扩展名兜底（没有勾选任何格式时）
_FALLBACK_SUFFIX = ".zip"


class SettingsDialog(QDialog):
    """Stage preferences until Save, while explicit help and update actions run immediately."""

    def __init__(
        self,
        settings: Settings,
        theme: ThemeService,
        *,
        integration: ShellIntegration | None = None,
        temp_root: Path | None = None,
        parent=None,
        page=None,
    ) -> None:
        super().__init__(parent)
        self.settings = settings
        self.theme = theme
        self.integration = integration or ShellIntegration(settings)
        self._m = theme.metrics()
        self._temp_root = Path(temp_root) if temp_root else self._read_temp_root()

        self.setWindowTitle(tr("设置"))
        self.setProperty("settingsDialog", True)
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.CustomizeWindowHint
                            | Qt.WindowType.WindowTitleHint | Qt.WindowType.WindowCloseButtonHint)
        # Qt 6.10's Windows plugin forces a maximize box for an unbounded
        # QWindow, even with CustomizeWindowHint. Retain drag resizing.
        self.setMaximumHeight(self.maximumHeight() - 1)
        self.setModal(True)

        status = self.integration.status()
        self._registered: set[str] = set(status.extensions)
        self._custom_exts: list[str] = list(self.integration.custom_suffixes())
        self._initial_customs: list[str] = list(self._custom_exts)
        self._checks: dict[str, QCheckBox] = {}

        m = self._m
        self._navigation = SettingsNavigation(theme)
        self._navigation.setAccessibleName(self.windowTitle())
        self._pages = QStackedWidget()
        self._pages.setObjectName("settingsContents")
        self._page_rows = {}
        self.shortcut_page = ShortcutPage(load_bindings(settings))
        self.guide_page = GuidePage(self.shortcut_page.bindings)
        self.shortcut_page.edited.connect(lambda: self.guide_page.refresh(self.shortcut_page.bindings))
        self.checker = getattr(parent, "updates", None) or UpdateChecker(self)
        self.updates_page = UpdatesPage(self.checker, settings)
        self.feedback_page = FeedbackPage(theme, getattr(parent, "diagnostic_archives", lambda: ()))
        self.about_page = AboutPage()
        for key, label, section in (
            ("integration", tr("系统集成"), self._build_integration_page(status)),
            ("temp", tr("临时目录"), self._build_temp_page()),
            ("general", tr("常规"), self._build_general_page()),
            ("preview", tr("预览"), self._build_preview_page()),
            ("password", tr("密码"), self._build_password_page()),
            ("shortcuts", tr("快捷键"), self.shortcut_page),
            ("guide", tr("使用说明"), self.guide_page),
            ("updates", tr("更新"), self.updates_page),
            ("feedback", tr("问题反馈"), self.feedback_page),
            ("about", tr("关于"), self.about_page),
        ):
            self._page_rows[key] = self._navigation.count()
            item = QListWidgetItem(label)
            item.setToolTip(label)
            self._navigation.addItem(item)
            section.setAccessibleName(label)
            if key in ("shortcuts", "updates"):
                section.setProperty("role", "settingsPage")
                self._pages.addWidget(section)
                continue
            area = QScrollArea()
            area.setObjectName("settingsPage")
            area.setAccessibleName(label)
            area.setWidgetResizable(True)
            area.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            section.setProperty("role", "settingsPage")
            area.setWidget(section)
            self._pages.addWidget(area)
        self._navigation.currentRowChanged.connect(self._pages.setCurrentIndex)
        self._navigation.setCurrentRow(self._page_rows.get(page, 0))

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            self,
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        buttons.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        buttons.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        self._save = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self._save.setText(tr("保存"))
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(tr("取消"))
        buttons.layout().setSpacing(m.space_tight)
        for button in buttons.buttons():
            button.setMinimumWidth(m.settings_button_width)

        frame = QVBoxLayout(self)
        frame.setContentsMargins(0, 0, 0, 0)
        frame.setSpacing(0)
        title_row = CaptionRow(self)
        title_row.setFixedHeight(m.dialog_caption_height)
        header = QHBoxLayout(title_row)
        header.setContentsMargins(m.settings_title_inset, 0, m.caption_button_width + m.space_xs, 0)
        title = SettingsTitle(self.windowTitle(), theme)
        header.addWidget(title, 0, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        header.addStretch()
        self._caption = WindowsCaption.attach(self, title_row)
        frame.addWidget(title_row)
        title_row.setVisible(self._caption is not None)
        content = QWidget(self)
        content.setObjectName("settingsChrome")
        content.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        frame.addWidget(content, 1)
        columns = QHBoxLayout(content)
        columns.setContentsMargins(m.space_md, m.space_xs, m.space_md, m.space_md)
        columns.setSpacing(m.space_inline)
        columns.addWidget(self._navigation)
        self._panel = QWidget()
        self._panel.setObjectName("settingsPanel")
        self._panel.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        columns.addWidget(self._panel, 1)
        body = QVBoxLayout(self._panel)
        body.setContentsMargins(m.settings_body_inset, m.space_md, m.settings_body_inset, m.space_md)
        body.setSpacing(m.space_md)
        body.addWidget(self._pages, 1)
        self.reset_shortcuts = QPushButton(tr("恢复本页默认值"))
        self.reset_shortcuts.setAutoDefault(False)
        self.reset_shortcuts.clicked.connect(lambda: self.shortcut_page.reset())
        reset = QHBoxLayout()
        reset.addWidget(self.reset_shortcuts)
        reset.addStretch()
        actions = QHBoxLayout()
        actions.addStretch()
        actions.addWidget(buttons)
        body.addLayout(WrappingRow(reset, actions, stretch_first=True))
        self._pages.currentChanged.connect(self._page_changed)
        self._page_changed(self._pages.currentIndex())
        self._refresh_theme()
        theme.changed.connect(self._refresh_theme)
        self.ensurePolished()
        sidebar_width = max(m.nav_width, self._navigation.sizeHintForColumn(0) + m.space_lg)
        self._sidebar_width = sidebar_width
        self._navigation.setFixedWidth(sidebar_width)
        # Keep long translations readable at the configured font size.
        page_width = max(
            self._pages.widget(i).widget().minimumSizeHint().width()
            for i in range(self._page_rows["shortcuts"])
        )
        area = self._pages.widget(0)
        scroll_width = area.verticalScrollBar().sizeHint().width() + 2 * area.frameWidth()
        insets = body.contentsMargins()
        content_width = max(m.control_height * 19, page_width + scroll_width + insets.left() + insets.right())
        available = available_screen_size(self)
        preferred = QSize(max(820, sidebar_width + content_width + 2 * m.space_md + columns.spacing()), 700)
        self.setMinimumSize(QSize(580, 390).boundedTo(available))
        if self._caption is not None:
            self.winId()
        saved = settings.value(KEY_SETTINGS_SIZE)
        if isinstance(saved, QSize) and saved.isValid():
            preferred = saved
        self.resize(preferred.expandedTo(self.minimumSize()).boundedTo(available))
        position = settings.value(KEY_SETTINGS_POSITION)
        if isinstance(position, QPoint):
            screen = QGuiApplication.screenAt(position)
            if screen and screen.availableGeometry().contains(position + QPoint(self.width() - 1, m.dialog_caption_height)):
                self.move(position)
        self._navigation.setFocus(Qt.FocusReason.OtherFocusReason)

    def _page_changed(self, row):
        self.reset_shortcuts.setVisible(row == self._page_rows["shortcuts"])

    def resizeEvent(self, event):  # noqa: N802
        if hasattr(self, "_sidebar_width"):
            self._navigation.setFixedWidth(min(self._sidebar_width, max(self._m.nav_width, self.width() // 4)))
        super().resizeEvent(event)
        if self.isVisible() and getattr(self, "_caption", None) is not None:
            self._caption.sync_button_bounds()

    def done(self, result):
        if result != QDialog.DialogCode.Accepted:
            self.checker.source_changed(self.settings.value(KEY_UPDATE_SOURCE, "auto"))
            self.theme.preview_mode(None)
        if self.isVisible():
            self.settings.set_value(KEY_SETTINGS_SIZE, self.size())
            self.settings.set_value(KEY_SETTINGS_POSITION, self.pos())
        super().done(result)

    def reject(self):
        if self.shortcut_page.editor is not None:
            self.shortcut_page.editor.dismiss()
            return
        super().reject()

    def nativeEvent(self, event_type, message):  # noqa: N802
        caption = getattr(self, "_caption", None)
        if caption is not None:
            result = caption.handle(message)
            if result is not None:
                return result
        return super().nativeEvent(event_type, message)

    def showEvent(self, event):  # noqa: N802
        super().showEvent(event)
        if self._caption is not None:
            self._caption.apply(self.theme.palette().chrome)

    def event(self, event):
        result = super().event(event)
        if (event.type() == QEvent.Type.DevicePixelRatioChange and self.isVisible()
                and getattr(self, "_caption", None) is not None):
            self._caption.apply(self.theme.palette().chrome)
        return result

    def _refresh_theme(self):
        stylesheet = self.theme.stylesheet() if self.theme.application is None else ""
        if self.styleSheet() != stylesheet:
            self.setStyleSheet(stylesheet)
        palette = self.theme.palette()
        color = palette.text_secondary
        variant = "primary" if palette.mode == "light" else "normal"
        if self._save.property("variant") != variant:
            self._save.setProperty("variant", variant)
            self._save.style().unpolish(self._save)
            self._save.style().polish(self._save)
            self._save.update()
        if self._caption is not None and self.isVisible():
            set_dark_titlebar(int(self.winId()), palette.mode == "dark")
            self._caption.apply(self.theme.palette().chrome)
        for page, row in self._page_rows.items():
            self._navigation.item(row).setIcon(navigation_icon(page, color))
        for button in self.findChildren(QToolButton, "browseFolder"):
            button.setIcon(design_icon("folder_open", self._m.icon_sm, color))

    # ---- 系统集成 ---------------------------------------------------
    def _build_integration_page(self, status: ShellStatus) -> QWidget:
        page, layout = self._page()

        self._status_label = ParagraphLabel(self._status_text())
        self._status_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

        format_body = self._group(layout, tr("关联格式"))
        format_body.setSpacing(self._m.space_sm)
        format_body.addWidget(self._status_label)
        self._format_grid = QGridLayout()
        format_body.addLayout(self._format_grid)
        self._format_grid.setSpacing(self._m.space_sm)
        self._render_format_checks(set(status.extensions))

        custom_layout = self._group(layout, tr("自定义后缀"))
        custom_layout.setSpacing(self._m.space_sm)
        row = QHBoxLayout()
        row.setSpacing(self._m.space_sm)
        self._custom_edit = QLineEdit()
        self._custom_edit.setPlaceholderText(tr("例如 .psarc"))
        self._custom_edit.returnPressed.connect(self._add_custom)
        add_button = QPushButton(tr("添加"))
        add_button.clicked.connect(self._add_custom)
        row.addWidget(self._custom_edit, 1)
        row.addWidget(add_button)
        custom_layout.addLayout(row)
        self._custom_list = QListWidget()
        self._custom_list.setMaximumHeight(self._m.control_height * 4)
        for ext in self._custom_exts:
            self._custom_list.addItem(ext)
        custom_layout.addWidget(self._custom_list)
        remove_button = QPushButton(tr("移除选中"))
        remove_button.clicked.connect(self._remove_custom)
        custom_layout.addWidget(remove_button)

        menu_layout = self._group(layout, tr("右键菜单"))
        menu_layout.setSpacing(self._m.space_sm)
        self._add_session_check = WrappingCheckBox(tr("添加到当前合并会话（所有文件）"))
        self._add_session_check.setChecked(bool(status.add_to_session))
        self._open_with_check = WrappingCheckBox(tr("用 ZipMerge 打开（受支持格式）"))
        self._open_with_check.setChecked(bool(status.open_with))
        self._extract_here_check = WrappingCheckBox(tr("解压菜单（受支持格式）"))
        self._extract_here_check.setChecked(bool(status.extract_here))
        menu_layout.addWidget(self._add_session_check)
        menu_layout.addWidget(self._open_with_check)
        menu_layout.addWidget(self._extract_here_check)
        self._wrap_flat_check = WrappingCheckBox(tr("散文件解压到同名文件夹"))
        self._wrap_flat_check.setToolTip(tr("解压到此处时，为仅含散文件的压缩包创建同名文件夹"))
        self._wrap_flat_check.setChecked(self.settings.value(
            KEY_EXTRACT_HERE_WRAP_FLAT, DEFAULT_EXTRACT_HERE_WRAP_FLAT, type=bool,
        ))
        menu_layout.addWidget(self._wrap_flat_check)

        default_layout = self._group(layout, tr("系统操作（立即生效）"))
        default_layout.setSpacing(self._m.space_sm)
        hint = ParagraphLabel(tr("系统不允许程序静默抢占默认程序，需要在这里手动确认一次。"))
        default_layout.addWidget(hint)
        open_as_button = QPushButton(tr("打开「打开方式」对话框…"))
        open_as_button.clicked.connect(self._open_as_dialog)
        settings_button = QPushButton(tr("打开系统「默认应用」设置…"))
        settings_button.clicked.connect(self._open_default_apps)
        default_layout.addWidget(open_as_button)
        default_layout.addWidget(settings_button)

        undo_button = QPushButton(tr("一键撤销全部系统集成"))
        undo_button.setProperty("variant", "danger")
        undo_button.clicked.connect(self._unregister_all)
        default_layout.addWidget(undo_button)
        layout.addStretch(1)
        return page

    def _candidate_extensions(self) -> list[str]:
        return sorted(set(ARCHIVE_SUFFIXES) | set(self._custom_exts))

    def _checked_exts(self) -> set[str]:
        return {ext for ext, box in self._checks.items() if box.isChecked()}

    def _render_format_checks(self, checked: set[str]) -> None:
        while self._format_grid.count():
            item = self._format_grid.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        self._checks = {}
        for index, ext in enumerate(self._candidate_extensions()):
            box = QCheckBox(ext)
            box.setChecked(ext in checked)
            self._checks[ext] = box
            self._format_grid.addWidget(box, index // _FORMAT_COLUMNS, index % _FORMAT_COLUMNS)

    def _rebuild_format_checks(self) -> None:
        checked = self._checked_exts() if self._checks else set(self._registered)
        self._render_format_checks(checked)

    def _add_custom(self) -> None:
        suffix = normalize_suffix(self._custom_edit.text())
        if not suffix:
            QMessageBox.warning(self, tr("后缀无效"), tr("请输入形如 .psarc 的扩展名。"))
            return
        self._custom_edit.clear()
        if suffix in ARCHIVE_SUFFIXES:
            self._status_label.setText(tr("{0} 属于内置格式，无需自定义。", suffix))
            return
        if suffix not in self._custom_exts:
            self._custom_exts.append(suffix)
            self._custom_list.addItem(QListWidgetItem(suffix))
            self._rebuild_format_checks()

    def _remove_custom(self) -> None:
        item = self._custom_list.currentItem()
        if item is None:
            return
        suffix = item.text()
        self._custom_list.takeItem(self._custom_list.row(item))
        if suffix in self._custom_exts:
            self._custom_exts.remove(suffix)
        self._rebuild_format_checks()

    def _open_as_dialog(self) -> None:
        sample = self._make_sample_file()
        if sample is None:
            QMessageBox.warning(self, tr("无法创建示例文件"), tr("临时目录不可写，请检查后重试。"))
            return
        QProcess.startDetached("rundll32.exe", ["shell32.dll,OpenAs_RunDLL", str(sample)])

    def _open_default_apps(self) -> None:
        QDesktopServices.openUrl(QUrl("ms-settings:defaultapps"))

    def _unregister_all(self) -> None:
        answer = QMessageBox.question(
            self,
            tr("撤销系统集成"),
            tr("将移除全部文件关联、右键菜单与「默认应用」登记，确定继续吗？"),
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.integration.unregister()
        self._registered = set()
        self._render_format_checks(set())
        self._add_session_check.setChecked(False)
        self._open_with_check.setChecked(False)
        self._extract_here_check.setChecked(False)
        self._status_label.setText(self._status_text())

    def _make_sample_file(self) -> Path | None:
        checked = sorted(self._checked_exts())
        suffix = checked[0] if checked else _FALLBACK_SUFFIX
        folder = Path(tempfile.gettempdir()) / "ZipMerge"
        try:
            folder.mkdir(parents=True, exist_ok=True)
            sample = folder / tr("ZipMerge 示例{0}", suffix)
            if not sample.exists():
                sample.write_bytes(b"")
        except OSError:
            return None
        return sample

    def _status_text(self) -> str:
        status = self.integration.status()
        if not status.registered:
            return tr("当前尚未注册系统集成。")
        pieces = [tr("已关联 ") + tr("、").join(status.extensions) if status.extensions else tr("未关联任何格式")]
        pieces.append(tr("右键「添加到当前合并会话」已开启") if status.add_to_session
                      else tr("右键「添加到当前合并会话」已关闭"))
        pieces.append(tr("右键「用 ZipMerge 打开」已开启") if status.open_with
                      else tr("右键「用 ZipMerge 打开」已关闭"))
        pieces.append(tr("右键解压菜单已开启") if status.extract_here
                      else tr("右键解压菜单已关闭"))
        pieces.append(tr("已登记到系统「默认应用」") if status.capabilities
                      else tr("未登记到系统「默认应用」"))
        return tr("；").join(pieces) + tr("。")

    # ---- 临时目录 ---------------------------------------------------
    def _build_temp_page(self) -> QWidget:
        page, layout = self._page()

        location = self._group(layout, tr("位置"))
        self._temp_edit = QLineEdit(str(self._temp_root))
        self._temp_edit.textChanged.connect(self._refresh_usage)
        browse = QToolButton()
        browse.setObjectName("browseFolder")
        browse.setProperty("variant", "ghost")
        browse.setToolTip(tr("选择临时目录"))
        browse.setAccessibleName(browse.toolTip())
        browse.clicked.connect(self._prompt_temp_root)
        row = QWidget()
        row_layout = QHBoxLayout(row)
        row_layout.setContentsMargins(0, 0, 0, 0)
        row_layout.setSpacing(self._m.space_sm)
        row_layout.addWidget(self._temp_edit, 1)
        row_layout.addWidget(browse)
        self._temp_edit.setAccessibleName(tr("临时目录"))
        location.addLayout(WrappingRow.widgets(QLabel(tr("临时目录")), row, stretch_first=False))

        usage_layout = self._group(layout, tr("清理（立即生效）"))
        usage_layout.setSpacing(self._m.space_sm)
        self._usage_label = QLabel("")
        self._usage_label.setProperty("variant", "secondary")
        refresh = QPushButton(tr("刷新"))
        refresh.clicked.connect(self._refresh_usage)
        self._clear_button = clear = QPushButton(tr("清空临时文件"))
        clear.clicked.connect(self._clear_temp)
        self._usage_label.setWordWrap(True)
        usage_layout.addWidget(self._usage_label)
        usage_layout.addLayout(WrappingRow.widgets(refresh, clear))

        self._clean_check = WrappingCheckBox(tr("关闭标签页时清理该会话的临时文件"))
        self._clean_check.setChecked(self._read_bool(KEY_TEMP_CLEAN_ON_CLOSE, DEFAULT_CLEAN_ON_CLOSE))
        usage_layout.addWidget(self._clean_check)

        layout.addStretch(1)
        self._refresh_usage()
        return page

    def refresh_usage(self) -> None:
        """刷新当前临时目录占用（供设置页与外部调用）。"""
        self._refresh_usage()

    def _active_sessions(self):
        window = self.parentWidget()
        return window.active_session_dirs() if hasattr(window, "active_session_dirs") else set()

    def _temp_draft_changed(self):
        pending = self._temp_edit.text().strip() != str(self._temp_root)
        self._clear_button.setEnabled(not pending)
        if pending:
            self._usage_label.setText(tr("目录尚未保存，暂不可清理"))
        return pending

    def _refresh_usage(self) -> None:
        if self._temp_draft_changed():
            return
        try:
            paths = owned_sessions(self._temp_root, self._active_sessions())
            count, size = session_usage(paths)
            self._usage_label.setText(tr("可清理 {0} 个文件 · {1}", count, fmt.human_size(size)))
            self._clear_button.setEnabled(bool(paths))
        except OSError as exc:
            self._usage_label.setText(tr("无法读取临时目录"))
            self._usage_label.setToolTip(str(exc))
            self._clear_button.setEnabled(False)

    def _clear_temp(self) -> None:
        if self._temp_draft_changed():
            return
        try:
            paths = owned_sessions(self._temp_root, self._active_sessions())
            if not paths:
                return
            count, size = session_usage(paths)
            answer = QMessageBox.question(
                self, tr("清空临时文件"),
                tr("仅清理已关闭的 ZipMerge 会话。目录为\n{0}\n共 {1} 个文件，约 {2}。确定清理吗？",
                   session_root(self._temp_root), count, fmt.human_size(size)),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
            removed = clear_sessions(self._temp_root, paths, self._active_sessions())
            if removed != len(paths):
                QMessageBox.warning(self, tr("清空临时文件"), tr("有 {0} 个会话目录未清理，请检查文件占用和权限。", len(paths) - removed))
        except OSError as exc:
            QMessageBox.warning(self, tr("无法读取临时目录"), str(exc))
        self._refresh_usage()

    def _prompt_temp_root(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, tr("选择临时目录"), str(self._temp_root))
        if chosen:
            self._temp_edit.setText(chosen)
            self._refresh_usage()

    # ---- 常规 -------------------------------------------------------
    def _build_general_page(self) -> QWidget:
        page, layout = self._page()

        self._language_combo = QComboBox()
        self._language_combo.addItem(tr("跟随系统"), "system")
        for code, native_name in LANGUAGES.items():
            self._language_combo.addItem(native_name, code)
        self._select(self._language_combo, self.settings.value(KEY_LANGUAGE, "system"), "system")
        self._language_combo.setAccessibleName(tr("界面语言"))
        hint = ParagraphLabel(tr("更改语言后，下次启动 ZipMerge 时生效。"))

        fields = self._group(layout, tr("外观"))
        fields.setSpacing(self._m.space_inline)
        choice = QWidget()
        choice.setObjectName("themeChoice")
        choice.setAccessibleName(tr("主题模式"))
        choice.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        segments = QHBoxLayout(choice)
        inset = self._m.settings_segment_inset
        segments.setContentsMargins(inset, inset, inset, inset)
        segments.setSpacing(0)
        self._modes = QButtonGroup(choice)
        for index, mode in enumerate(_MODE_ORDER):
            button = QPushButton(tr(MODE_LABELS[mode]))
            button.setCheckable(True)
            button.setAutoDefault(False)
            button.setChecked(mode == self.theme.mode_preference)
            self._modes.addButton(button, index)
            segments.addWidget(button, 1)
        choice.setMinimumWidth(self._m.settings_segment_width * len(_MODE_ORDER) + 2 * inset)
        self._modes.idClicked.connect(self._preview_theme)
        fields.addLayout(WrappingRow.widgets(QLabel(tr("主题模式")), choice))

        self._font_spin = QSpinBox()
        self._font_spin.setRange(FONT_SCALE_MIN, FONT_SCALE_MAX)
        self._font_spin.setSingleStep(FONT_SCALE_STEP)
        self._font_spin.setSuffix(" %")
        self._font_spin.setValue(self.theme.font_scale)
        self._field(fields, tr("界面字号"), self._font_spin)
        font_label = QLabel(f"Inter / {ui_family()}")
        font_label.setProperty("variant", "secondary")
        font_label.setWordWrap(True)
        fields.addLayout(WrappingRow.widgets(QLabel(tr("界面字体")), font_label))

        self._layout_combo = QComboBox()
        for mode in LAYOUTS:
            self._layout_combo.addItem(tr(LAYOUT_LABELS[mode]), mode)
        self._select(self._layout_combo, self.settings.value(KEY_LAYOUT, LAYOUTS[0]), LAYOUTS[0])
        self._field(fields, tr("布局模式"), self._layout_combo)

        language = self._group(layout, tr("语言"))
        language.setSpacing(self._m.space_sm)
        self._field(language, tr("界面语言"), self._language_combo)
        language.addWidget(hint)

        export_form = self._group(layout, tr("导出默认值"))
        export_form.setSpacing(self._m.space_inline)
        self._output_edit = QLineEdit(str(self.settings.value(KEY_OUTPUT_DIR, "") or ""))
        self._output_edit.setPlaceholderText(tr("例如 D:\\交付"))
        self._output_edit.setClearButtonEnabled(True)
        browse = QToolButton()
        browse.setObjectName("browseFolder")
        browse.setProperty("variant", "ghost")
        browse.setToolTip(tr("选择输出文件夹"))
        browse.setAccessibleName(browse.toolTip())
        browse.clicked.connect(self._prompt_output_dir)
        output_row = QWidget()
        output_layout = QHBoxLayout(output_row)
        output_layout.setContentsMargins(0, 0, 0, 0)
        output_layout.setSpacing(self._m.space_sm)
        output_layout.addWidget(self._output_edit, 1)
        output_layout.addWidget(browse)
        self._output_edit.setAccessibleName(tr("默认输出目录"))
        export_form.addLayout(WrappingRow.widgets(QLabel(tr("默认输出目录")), output_row, stretch_first=False))

        self._format_combo = QComboBox()
        for value, suffix in FORMATS:
            self._format_combo.addItem(tr("{0}（{1}）", value.upper(), suffix), value)
        self._select(self._format_combo, self.settings.value(KEY_OUTPUT_FORMAT, "zip"), "zip")
        self._field(export_form, tr("默认输出格式"), self._format_combo)

        self._level_combo = QComboBox()
        for level, label in LEVELS:
            self._level_combo.addItem(tr("{0}（{1}）", tr(label), level), level)
        self._select(self._level_combo, self.settings.value(KEY_OUTPUT_LEVEL, DEFAULT_LEVEL, int), DEFAULT_LEVEL)
        self._field(export_form, tr("默认压缩级别"), self._level_combo)

        layout.addStretch(1)
        return page

    def _preview_theme(self, index):
        self.theme.preview_mode(_MODE_ORDER[index])

    def _prompt_output_dir(self) -> None:
        start = self._output_edit.text().strip() or str(Path.home())
        chosen = QFileDialog.getExistingDirectory(self, tr("选择输出文件夹"), start)
        if chosen:
            self._output_edit.setText(chosen)

    # ---- 预览 -------------------------------------------------------
    def _build_preview_page(self) -> QWidget:
        page, layout = self._page()
        form = self._group(layout, tr("预览"))
        form.setSpacing(self._m.space_inline)

        self._text_spin = QSpinBox()
        self._text_spin.setRange(1, 512)
        self._text_spin.setSuffix(" MB")
        self._text_spin.setValue(max(1, self._read_int(KEY_PREVIEW_TEXT_LIMIT, DEFAULT_TEXT_LIMIT) // (1024 * 1024)))
        self._field(form, tr("文本预览上限"), self._text_spin)

        self._pixels_spin = QSpinBox()
        self._pixels_spin.setRange(1, 512)
        self._pixels_spin.setSuffix(tr(" 百万像素"))
        self._pixels_spin.setValue(max(1, self._read_int(KEY_PREVIEW_IMAGE_PIXELS, DEFAULT_IMAGE_PIXELS) // 1_000_000))
        self._field(form, tr("图片解码上限"), self._pixels_spin)

        self._cache_spin = QSpinBox()
        self._cache_spin.setRange(1, 64)
        self._cache_spin.setSuffix(tr(" 个文件"))
        self._cache_spin.setValue(max(1, self._read_int(KEY_PREVIEW_CACHE_LIMIT, DEFAULT_CACHE_LIMIT)))
        self._field(form, tr("波形缓存上限"), self._cache_spin)

        self._video_limit_spin = QSpinBox()
        self._video_limit_spin.setRange(64, 8192)
        self._video_limit_spin.setSingleStep(64)
        self._video_limit_spin.setSuffix(" MB")
        self._video_limit_spin.setValue(
            max(
                64,
                self._read_int(KEY_PREVIEW_VIDEO_AUTO_LIMIT, DEFAULT_VIDEO_AUTO_LIMIT)
                // (1024 * 1024),
            )
        )
        self._video_limit_spin.setToolTip(
            tr("压缩包内不超过此大小的视频可自动提取，开始播放时才解码。")
        )
        self._field(form, tr("视频自动提取上限"), self._video_limit_spin)

        layout.addStretch(1)
        return page

    # ---- 密码 -------------------------------------------------------
    def _build_password_page(self) -> QWidget:
        page, layout = self._page()
        self._remember_check = WrappingCheckBox(tr("在本会话内记住为加密包输入的密码"))
        self._remember_check.setChecked(self._read_bool(KEY_REMEMBER_PASSWORD, False))
        hint = ParagraphLabel(tr("密码只保留在内存里，关闭程序即失效，不写入磁盘。"))
        fields = self._group(layout, tr("密码"))
        fields.addWidget(self._remember_check)
        fields.addWidget(hint)
        layout.addStretch(1)
        return page

    # ---- 落盘 -------------------------------------------------------
    def apply(self) -> None:
        """写入全部设置与系统集成项；仅应在用户确认后调用。"""
        self._apply_integration()
        self._apply_settings()
        self._apply_theme()
        self.settings.sync()

    def _apply_integration(self) -> None:
        removed = [ext for ext in self._initial_customs if ext not in self._custom_exts]
        self.integration.set_custom_suffixes(self._custom_exts)
        if removed:
            self.integration.unregister_extensions(removed)
        self.integration.apply(
            sorted(self._checked_exts()),
            add_to_session=self._add_session_check.isChecked(),
            open_with=self._open_with_check.isChecked(),
            extract_here=self._extract_here_check.isChecked(),
        )

    def _apply_settings(self) -> None:
        save_bindings(self.settings, self.shortcut_page.bindings)
        self.settings.set_value(KEY_UPDATE_SOURCE, self.updates_page.source.currentData())
        self.checker.source_changed(self.updates_page.source.currentData())
        auto = self.updates_page.auto.isChecked()
        self.settings.set_value(KEY_UPDATE_AUTO, auto)
        if self.checker.auto_action is not None:
            self.checker.auto_action.setChecked(auto)
        self.settings.set_value(KEY_EXTRACT_HERE_WRAP_FLAT, self._wrap_flat_check.isChecked())
        self.settings.set_value(KEY_LANGUAGE, self._language_combo.currentData())
        self.settings.set_value(KEY_TEMP_ROOT, self._temp_edit.text().strip())
        self.settings.set_value(KEY_TEMP_CLEAN_ON_CLOSE, self._clean_check.isChecked())
        output_dir = self._output_edit.text().strip()
        # 用户在设置页指定了新的输出目录 ⇒ 停止「跟随首个源包目录」的自动行为
        if output_dir != str(self.settings.value(KEY_OUTPUT_DIR, "") or ""):
            self.settings.set_value(KEY_OUTPUT_DIR_AUTO, False)
        self.settings.set_value(KEY_OUTPUT_DIR, output_dir)
        self.settings.set_value(KEY_OUTPUT_FORMAT, str(self._format_combo.currentData()))
        self.settings.set_value(KEY_OUTPUT_LEVEL, int(self._level_combo.currentData()))
        self.settings.set_value(KEY_LAYOUT, str(self._layout_combo.currentData()))
        self.settings.set_value(KEY_PREVIEW_TEXT_LIMIT, int(self._text_spin.value()) * 1024 * 1024)
        self.settings.set_value(KEY_PREVIEW_IMAGE_PIXELS, int(self._pixels_spin.value()) * 1_000_000)
        self.settings.set_value(KEY_PREVIEW_CACHE_LIMIT, int(self._cache_spin.value()))
        self.settings.set_value(
            KEY_PREVIEW_VIDEO_AUTO_LIMIT,
            int(self._video_limit_spin.value()) * 1024 * 1024,
        )
        self.settings.set_value(KEY_REMEMBER_PASSWORD, self._remember_check.isChecked())
        self.settings.set_value(KEY_FONT_SCALE, int(self._font_spin.value()))

    def _apply_theme(self) -> None:
        self.theme.set_mode(_MODE_ORDER[self._modes.checkedId()])
        self.theme.set_font_scale(int(self._font_spin.value()))
        self.settings.set_value(KEY_THEME_MODE, self.theme.mode_preference)

    # ---- 内部工具 ---------------------------------------------------
    def _page(self) -> tuple[QWidget, QVBoxLayout]:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        return page, layout

    def _group(self, layout, title):
        m = self._m
        label = QLabel(title)
        label.setProperty("variant", "secondary")
        label.setWordWrap(True)
        layout.addSpacing(m.space_xs)
        layout.addWidget(label)
        layout.addSpacing(m.settings_label_gap)
        card = QWidget()
        card.setProperty("role", "settingsCard")
        card.setAccessibleName(title)
        card.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        body = QVBoxLayout(card)
        body.setContentsMargins(m.space_lg + 1, m.settings_card_gap + 1, m.space_lg + 1, m.settings_card_gap + 1)
        layout.addWidget(card)
        layout.addSpacing(m.settings_card_gap)
        return body

    def _field(self, layout, title, control):
        label = QLabel(title)
        label.setBuddy(control)
        control.setAccessibleName(title)
        control.setMinimumWidth(self._m.settings_field_width)
        layout.addLayout(WrappingRow.widgets(label, control))

    def _read_temp_root(self) -> Path:
        raw = str(self.settings.value(KEY_TEMP_ROOT, "") or "").strip()
        return Path(raw) if raw else default_root()

    def _read_bool(self, key: str, default: bool) -> bool:
        value = self.settings.value(key, default)
        if isinstance(value, bool):
            return value
        if isinstance(value, str):
            return value.strip().lower() in {"1", "true", "yes", "on"}
        return bool(value) if value is not None else default

    def _read_int(self, key: str, default: int) -> int:
        try:
            return int(self.settings.value(key, default))
        except (TypeError, ValueError):
            return default

    @staticmethod
    def _select(combo: QComboBox, want, fallback) -> None:
        index = combo.findData(want)
        if index < 0:
            index = combo.findData(fallback)
        combo.setCurrentIndex(max(0, index))
