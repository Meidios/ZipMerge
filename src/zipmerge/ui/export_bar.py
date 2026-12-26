"""导出栏：命名模板字段、输出位置与格式，实时预览最终文件名。

对应 PLAN 6.6 的底部导出栏与 7.7 的命名模板。栏本身只负责收集选项并发出
:attr:`ExportBar.export_requested`，真正的导出执行由 :mod:`export_runner` 完成。
"""

from __future__ import annotations

import json
from threading import Event
from pathlib import Path

from PySide6.QtCore import QObject, QRunnable, QThreadPool, QEvent, QPoint, QSignalBlocker, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QFontMetrics, QPalette, QStandardItemModel
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QStyle,
    QStyleOptionComboBox,
    QStylePainter,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from zipmerge.i18n import tr
from .design.widgets import WrappingRow
from ..core.file_state import await_scan, scan_disk
from ..core.nodes import NodeKind
from ..engine import ArchiveCancelled
from ..core import (
    DEFAULT_TEMPLATE,
    TEMPLATE_FIELDS,
    ExportOptions,
    MergeSession,
    NamingFields,
    render_filename,
    suggest_content_tag,
)
from ..util.settings import (
    DEFAULT_OUTPUT_DIR_AUTO,
    KEY_ACTIVE_TEMPLATE,
    KEY_NAMING_CONTENT,
    KEY_NAMING_DATE_MODE,
    KEY_NAMING_VERSION_MODE,
    KEY_NAMING_PROJECT,
    KEY_NAMING_REQUIREMENT,
    KEY_NAMING_TEMPLATE,
    KEY_NAMING_VERSION,
    KEY_OUTPUT_DIR,
    KEY_OUTPUT_DIR_AUTO,
    KEY_OUTPUT_FORMAT,
    KEY_OUTPUT_LEVEL,
    KEY_TEMPLATES,
    Settings,
)
from . import fmt
from .design import icon as design_icon
from .design.motion import fade_in
from .design.icons import settings_icon
from .design.tokens import COMFORTABLE, Palette, palette_for
from .output_path import OutputPathField
from .target_model import ARCHIVE_EXT
from .temporary_archive import TemporaryArchiveCard

#: 输出格式：显示名 → 扩展名
FORMATS: tuple[tuple[str, str], ...] = (("zip", ".zip"), ("7z", ".7z"))

#: 压缩级别：级别 → 显示名（PLAN 7.6 默认标准 5）
LEVELS: tuple[tuple[int, str], ...] = ((1, "快速"), (5, "标准"), (9, "最大"))

DEFAULT_LEVEL = 5
VERSION_CHOICES = (*(f"v{i}" for i in range(1, 11)), "Demo", "Final")

#: 模板条目字段（JSON 存储结构，PLAN 6.6 新增 3）
TEMPLATE_KEYS: tuple[str, ...] = (
    "name", "template", "project", "requirement", "content", "date_mode", "version", "version_mode"
)

#: 未套用任何模板时的下拉选项
CUSTOM_TEMPLATE_LABEL = "（自定义）"

#: 模板库为空时由旧 naming/* 键生成的兜底条目名
DEFAULT_TEMPLATE_NAME = "默认"


class _ExportOptionCombo(QComboBox):
    """Keep a muted caption inside the closed selector and plain values in its list."""

    def __init__(self, caption: str) -> None:
        super().__init__()
        self.setAccessibleName(caption)
        self.setToolTip(caption)
        self._caption = caption + " ·"

    def _caption_font(self):
        font = self.font()
        font.setPixelSize(round(self.fontInfo().pixelSize() * COMFORTABLE.font_small / COMFORTABLE.font_body))
        return font

    def _caption_width(self) -> int:
        return QFontMetrics(self._caption_font()).horizontalAdvance(self._caption) + COMFORTABLE.space_xs

    def sizeHint(self) -> QSize:  # noqa: N802 - Qt API
        return super().sizeHint() + QSize(self._caption_width(), 0)

    def minimumSizeHint(self) -> QSize:  # noqa: N802 - Qt API
        return self.sizeHint()

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt API
        option = QStyleOptionComboBox()
        self.initStyleOption(option)
        painter = QStylePainter(self)
        painter.drawComplexControl(QStyle.ComplexControl.CC_ComboBox, option)
        area = self.style().subControlRect(QStyle.ComplexControl.CC_ComboBox, option,
                                           QStyle.SubControl.SC_ComboBoxEditField, self)
        painter.save()
        painter.setFont(self._caption_font())
        painter.setPen(option.palette.color(QPalette.ColorRole.PlaceholderText))
        painter.drawText(area, Qt.AlignLeft | Qt.AlignVCenter | Qt.TextSingleLine, self._caption)
        painter.restore()
        option.rect.adjust(self._caption_width(), 0, 0, 0)
        painter.drawControl(QStyle.ControlElement.CE_ComboBoxLabel, option)


class _TemplateComboBox(QComboBox):
    """Keep template values in the model and management commands in the popup."""

    def __init__(self) -> None:
        super().__init__()
        self._dismiss_on_release = False
        self._menu = QMenu(self)
        self._menu.setObjectName("templatePopup")
        self._menu.installEventFilter(self)
        self._menu.aboutToHide.connect(super().hidePopup)
        self._menu.triggered.connect(self._choose_template)

    def showPopup(self) -> None:  # noqa: N802 - Qt API
        menu = self._menu
        self._dismiss_on_release = False
        # PySide invalidates even shared QAction wrappers when QMenu.clear() sees them.
        for command in self.actions():
            menu.removeAction(command)
        menu.clear()
        current = None
        for row in range(self.count()):
            choice = menu.addAction(self.itemText(row).replace("&", "&&"))
            choice.setData(self.itemData(row))
            choice.setCheckable(True)
            if row == self.currentIndex():
                choice.setChecked(True)
                current = choice
        menu.addSeparator()
        menu.addActions(self.actions())
        menu.setMinimumWidth(self.width())
        top = self.mapToGlobal(QPoint())
        pos = top + QPoint(0, self.height())
        bounds = self.screen().availableGeometry()
        menu.setMaximumHeight(bounds.height())
        height = menu.sizeHint().height()
        below = bounds.bottom() + 1 - pos.y()
        if height > below and top.y() - bounds.top() > below:
            pos.setY(max(bounds.top(), top.y() - height))
        menu.popup(pos)
        menu.setActiveAction(current)

    def hidePopup(self) -> None:  # noqa: N802 - Qt API
        if self._menu.isVisible():
            self._menu.hide()
        else:
            super().hidePopup()

    def eventFilter(self, watched, event) -> bool:  # noqa: N802 - Qt API
        if watched is self._menu:
            kind = event.type()
            if kind in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick):
                self._dismiss_on_release = self.rect().contains(self.mapFromGlobal(event.globalPosition().toPoint()))
                if self._dismiss_on_release:
                    return True
            elif kind == QEvent.Type.MouseButtonRelease and self._dismiss_on_release:
                # Closing on release prevents Windows from replaying the press onto the selector.
                self._menu.hide()
                return True
            elif (kind == QEvent.Type.KeyPress and event.text().strip() and event.text().isprintable()
                  and not event.modifiers() & (Qt.AltModifier | Qt.ControlModifier | Qt.MetaModifier)):
                # The combo's native list already implements incremental template-name search.
                view = self.view()
                view.keyboardSearch(event.text())
                row = view.currentIndex().row()
                if row >= 0:
                    self._menu.setActiveAction(self._menu.actions()[row])
                return True
        return super().eventFilter(watched, event)

    def _choose_template(self, action: QAction) -> None:
        if action.isCheckable():
            name = action.data()
            row = self.findData(name) if name is not None else 0
            if row >= 0:
                self.setCurrentIndex(row)
                self.activated.emit(row)
                self.textActivated.emit(self.currentText())


class _VersionComboBox(QComboBox):
    def sizeHint(self) -> QSize:  # noqa: N802
        hint = super().sizeHint()
        # Leave ten full-width characters visible beside the arrow when space permits.
        text_width = self.fontMetrics().horizontalAdvance("版" * 10)
        hint.setWidth(max(hint.width(), text_width + 2 * COMFORTABLE.space_xl))
        return hint


class _VersionItems(QStandardItemModel):
    """Keep the popup label 'Custom' separate from its editable value."""

    custom_text = ""

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if role == Qt.ItemDataRole.EditRole and super().data(index, Qt.ItemDataRole.UserRole) == "custom":
            # Qt checks the current item's edit value on Enter/focus loss.
            # Returning the draft keeps a literal such as "Final" in custom mode.
            return self.custom_text
        return super().data(index, role)


class _EstimateResult(QObject):
    ready = Signal(object, int, object, str)


class _DiskEstimate(QRunnable):
    """Worker receives immutable disk references only, never widgets or live tree nodes."""

    def __init__(self, refs, cancelled):
        super().__init__()
        self.refs = refs
        self.cancelled = cancelled
        self.result = _EstimateResult()

    def run(self):
        count = size = 0
        for ref in self.refs:
            if self.cancelled.is_set():
                return
            try:
                directory = ref.kind is NodeKind.DISK_DIR
                if ref.baseline is None:
                    snapshot = scan_disk(Path(ref.disk_path), directory, self.cancelled)
                else:
                    snapshot = await_scan(ref.baseline, self.cancelled)
                size += sum(state.size for state in snapshot.files.values())
                if directory:
                    count += len(snapshot.files)
            except ArchiveCancelled:
                return
            except OSError as exc:
                self.result.ready.emit(self.cancelled, 0, 0, str(exc))
                return
        self.result.ready.emit(self.cancelled, count, size, "")


class ExportDraft:
    """Isolate workspace edits. Only explicit template library updates are shared."""

    def __init__(self, defaults):
        self.defaults = defaults
        self.values = {key: defaults.value(key) for key in (
            KEY_OUTPUT_DIR, KEY_OUTPUT_DIR_AUTO, KEY_OUTPUT_FORMAT, KEY_OUTPUT_LEVEL,
            KEY_NAMING_PROJECT, KEY_NAMING_REQUIREMENT, KEY_NAMING_CONTENT, KEY_NAMING_TEMPLATE,
            KEY_NAMING_DATE_MODE, KEY_NAMING_VERSION, KEY_NAMING_VERSION_MODE, KEY_ACTIVE_TEMPLATE,
        )}

    def value(self, key, default=None, type=None):
        if key == KEY_TEMPLATES:
            return self.defaults.value(key, default)
        value = self.values.get(key)
        if value is None:
            return default
        return type(value) if type else value

    def set_value(self, key, value):
        if key == KEY_TEMPLATES:
            self.defaults.set_value(key, value)
        else:
            self.values[key] = value


class ExportBar(QWidget):
    """底部导出栏。"""

    #: 参数为 :class:`~zipmerge.core.ExportOptions`
    export_requested = Signal(object)
    draft_changed = Signal()
    templates_changed = Signal()
    temporary_export_requested = Signal()

    def __init__(self, session: MergeSession, settings: Settings, parent=None) -> None:
        super().__init__(parent)
        self.session = session
        self._settings = settings
        self.setObjectName("exportBar")
        self.setProperty("role", "panel")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        # 竖向固定：多余高度全部让给上方三栏，导出栏永远贴在底部且高度不变（PLAN 7.7 界面 2）
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        self._palette: Palette = palette_for("dark")
        self._temporary_card = TemporaryArchiveCard()
        self._scan_cancel = Event()
        self._scan_timer = QTimer(self)
        self._scan_timer.setSingleShot(True)
        self._scan_timer.timeout.connect(self._scan_disk)
        self._estimating = False
        self._estimated_size = 0
        self._estimate_error = ""
        self._estimated_file_count = 0
        self._output_password = ""
        self._needs_password = False
        self._encryption_revision = 0

        self._template = str(settings.value(KEY_NAMING_TEMPLATE, DEFAULT_TEMPLATE) or DEFAULT_TEMPLATE)
        self._content_edited = False
        self._templates = self._load_templates()
        self._applying_template = False

        self._path_field = OutputPathField(str(settings.value(KEY_OUTPUT_DIR, "") or Path.home()))
        self._dir_edit = self._path_field.directory
        self._dir_edit.textEdited.connect(self._on_dir_text_edited)
        self._dir_edit.editingFinished.connect(self._on_dir_changed)
        self._browse_button = self._path_field.browse
        self._browse_button.clicked.connect(self._prompt_directory)

        self._format_combo = _ExportOptionCombo(tr("格式"))
        for value, suffix in FORMATS:
            self._format_combo.addItem(tr("{0}（{1}）", value.upper(), suffix), value)
        self._select_data(self._format_combo, settings.value(KEY_OUTPUT_FORMAT, "zip"), "zip")
        self._format_combo.currentIndexChanged.connect(self._on_format_changed)

        self._level_combo = _ExportOptionCombo(tr("压缩级别"))
        for level, label in LEVELS:
            self._level_combo.addItem(tr("{0}（{1}）", tr(label), level), level)
        self._select_data(self._level_combo, settings.value(KEY_OUTPUT_LEVEL, DEFAULT_LEVEL, int), DEFAULT_LEVEL)
        self._level_combo.currentIndexChanged.connect(self._on_level_changed)

        self._password_button = QToolButton()
        self._password_button.setObjectName("outputPassword")
        self._password_button.setText(tr("密码…"))
        self._password_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self._password_button.setToolTip(tr("设置仅在当前会话内保存的输出密码"))
        self._password_button.clicked.connect(self._prompt_output_password)

        self._template_combo = _TemplateComboBox()
        self._template_combo.setMinimumContentsLength(len(tr(CUSTOM_TEMPLATE_LABEL)))
        self._template_combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self._template_combo.setToolTip(tr("切换命名模板"))
        self._template_combo.setAccessibleName(tr("切换命名模板"))
        self._template_combo.addAction(tr("另存为模板…"), self.prompt_save_template)
        self._template_combo.addAction(tr("保存当前设置到模板"), self.save_current_to_template)
        self._act_rename_template = self._template_combo.addAction(tr("重命名模板…"), self.prompt_rename_template)
        self._act_delete_template = self._template_combo.addAction(tr("删除模板"), self.prompt_delete_template)
        self._template_combo.currentIndexChanged.connect(self._on_template_selected)

        self._template_button = QToolButton()
        self._template_button.setObjectName("editNamingTemplate")
        self._template_button.setIconSize(QSize(COMFORTABLE.icon_sm, COMFORTABLE.icon_sm))
        self._template_button.setMinimumSize(COMFORTABLE.control_height, COMFORTABLE.control_height)
        self._template_button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._template_button.setToolTip(tr("编辑命名模板"))
        self._template_button.clicked.connect(self.edit_template)

        self._project_edit = self._field(KEY_NAMING_PROJECT, tr("项目名"))
        self._requirement_edit = self._field(KEY_NAMING_REQUIREMENT, tr("需求名"))
        self._content_edit = self._field(KEY_NAMING_CONTENT, tr("内容标识"))
        defaults = self._settings_fields()
        self._date_edit = QLineEdit(NamingFields.today().date)
        self._date_edit.setObjectName("namingDate")
        self._date_edit.setReadOnly(True)
        self._date_edit.setAccessibleName(tr("日期"))
        self._date_toggle = QAction(tr("插入今日日期"), self._date_edit)
        self._date_toggle.setCheckable(True)
        self._date_toggle.setChecked(defaults["date_mode"] != "off")
        self._date_button = QToolButton()
        self._date_button.setObjectName("includeDate")
        self._date_button.setDefaultAction(self._date_toggle)
        self._date_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        self._date_button.setIconSize(QSize(COMFORTABLE.space_xl, COMFORTABLE.space_xl))
        self._date_button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._date_button.setAccessibleName(tr("插入今日日期"))
        self._date_toggle.toggled.connect(self._on_date_toggled)
        self._date_timer = QTimer(self)
        self._date_timer.timeout.connect(self._refresh_auto_date)
        self._date_timer.start(60_000)
        self._version_combo = _VersionComboBox()
        self._version_combo.setObjectName("namingVersion")
        self._version_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._version_combo.setMinimumContentsLength(4)
        self._version_items = _VersionItems(self._version_combo)
        self._version_combo.setModel(self._version_items)
        self._version_combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self._version_combo.setAccessibleName(tr("版本"))
        self._version_combo.setToolTip(tr("版本"))
        self._version_combo.addItem(tr("无"), "none")
        for preset in VERSION_CHOICES:
            self._version_combo.addItem(preset, preset)
        self._version_combo.addItem(tr("自定义"), "custom")
        self._set_version(defaults["version"], defaults["version_mode"])
        self._version_combo.currentIndexChanged.connect(self._on_version_selected)
        self._version_combo.editTextChanged.connect(self._on_custom_version_edited)
        self._version_combo.activated.connect(self._focus_custom_version)
        self._content_edit.textEdited.connect(self._on_content_edited)

        for edit in self._fields().values():
            edit.textChanged.connect(self._update_preview)
            edit.textChanged.connect(self._on_field_changed)

        self._export_button = QPushButton(tr("导出"))
        self._export_button.setProperty("variant", "primary")
        self._export_button.setToolTip(tr("按当前结构导出为单个压缩包"))
        self._export_button.clicked.connect(self.request_export)

        self._temporary_button = QPushButton(tr("生成临时包"))
        self._temporary_button.setToolTip(tr("生成到会话临时目录，完成后可直接拖拽发送"))
        self._temporary_button.clicked.connect(self.request_temporary_export)

        template_controls = QHBoxLayout()
        template_controls.setContentsMargins(0, 0, 0, 0)
        template_controls.setSpacing(COMFORTABLE.space_xs)
        template_label = QLabel(tr("模板"))
        template_label.setProperty("variant", "secondary")
        template_label.setBuddy(self._template_combo)
        template_controls.addWidget(self._template_combo)
        template_controls.addWidget(self._template_button)
        template_controls.addStretch()

        fields = QHBoxLayout()
        fields.setContentsMargins(0, 0, 0, 0)
        fields.setSpacing(COMFORTABLE.space_xs)
        for edit in (self._project_edit, self._requirement_edit, self._content_edit):
            label = QLabel(edit.accessibleName())
            label.setProperty("variant", "caption")
            label.setBuddy(edit)
            fields.addWidget(label)
            fields.addWidget(edit, 1)
        date_field = QHBoxLayout()
        date_field.setSpacing(0)
        date_field.addWidget(self._date_edit)
        date_field.addWidget(self._date_button)
        fields.addLayout(date_field)
        self._version_combo.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        fields.addWidget(self._version_combo, 1)
        naming = WrappingRow(template_controls, fields, stretch_first=False)
        dir_label = QLabel(tr("输出到"))
        dir_label.setProperty("variant", "secondary")
        dir_label.setBuddy(self._dir_edit)
        path_controls = QHBoxLayout()
        path_controls.addWidget(self._path_field)
        options = QHBoxLayout()
        options.setSpacing(COMFORTABLE.space_tight)
        options.addWidget(self._format_combo)
        options.addWidget(self._level_combo)
        options.addWidget(self._password_button)
        delivery = QHBoxLayout()
        delivery.setSpacing(COMFORTABLE.space_sm)
        delivery.addStretch()
        delivery.addWidget(self._temporary_button)
        delivery.addWidget(self._export_button)
        actions = WrappingRow(options, delivery, stretch_first=False, wrap_at_hint=True)
        output = WrappingRow(path_controls, actions, stretch_first=True, wrap_at_hint=True)

        form = QGridLayout()
        form.setContentsMargins(0, 0, 0, 0)
        form.setHorizontalSpacing(COMFORTABLE.space_md)
        form.setVerticalSpacing(COMFORTABLE.space_sm)
        form.setColumnStretch(1, 1)
        form.addWidget(template_label, 0, 0, Qt.AlignmentFlag.AlignTop)
        form.addLayout(naming, 0, 1)
        form.addWidget(dir_label, 1, 0, Qt.AlignmentFlag.AlignTop)
        form.addLayout(output, 1, 1)
        for label in (template_label, dir_label):
            label.setMinimumHeight(COMFORTABLE.control_height)
        self._template_button.setAccessibleName(self._template_button.toolTip())

        layout = QVBoxLayout(self)
        inset = COMFORTABLE.space_md
        gap = COMFORTABLE.space_sm
        layout.setContentsMargins(inset, gap, inset, gap)
        layout.setSpacing(gap)
        layout.addWidget(self._temporary_card)
        layout.addLayout(form)

        self._dir_edit.textChanged.connect(self._update_path_text)
        self._dir_edit.textChanged.connect(self.draft_changed)
        self.set_palette(self._palette)
        self._refresh_template_combo()
        self._update_template_combo_width()
        self.refresh_from_session()

    # ---- 对外 -------------------------------------------------------
    def set_palette(self, palette: Palette) -> None:
        self._palette = palette
        self._temporary_card.set_palette(palette)
        self._path_field.set_palette(palette)
        self._update_date_icon()
        self._browse_button.setIcon(design_icon("folder_open", 16, palette.text_secondary))
        self._template_button.setIcon(settings_icon(palette.text_secondary))
        self._password_button.setIcon(design_icon("key", 16, palette.text_secondary))

    def changeEvent(self, event) -> None:  # noqa: N802 - Qt 命名
        super().changeEvent(event)
        if event.type() in {QEvent.Type.FontChange, QEvent.Type.StyleChange}:
            # Children receive the new application font after their parent.
            QTimer.singleShot(0, self, self._update_template_combo_width)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._update_template_combo_width()

    def _update_template_combo_width(self) -> None:
        """为文字、左右内边距和下拉箭头预留空间，字体缩放后也不截断。"""
        if not hasattr(self, "_template_combo"):
            return
        text_width = self._template_combo.fontMetrics().horizontalAdvance(tr(CUSTOM_TEMPLATE_LABEL))
        inset_and_arrow = COMFORTABLE.space_sm + COMFORTABLE.space_xl + COMFORTABLE.space_xs
        self._template_combo.setMinimumWidth(text_width + inset_and_arrow)
        if hasattr(self, "_content_edit"):
            self._content_edit.setMinimumWidth(self._content_edit.fontMetrics().horizontalAdvance("SFX&AMB")
                                               + 2 * COMFORTABLE.space_xl)
        if hasattr(self, "_date_button"):
            self._date_edit.setFixedWidth(
                self._date_edit.fontMetrics().horizontalAdvance("88888888") + 2 * COMFORTABLE.space_lg)
        self._update_path_text()

    def fields(self) -> NamingFields:
        return NamingFields(
            project=self._project_edit.text().strip(),
            requirement=self._requirement_edit.text().strip(),
            content=self._content_edit.text().strip(),
            date=self._date_edit.text() if self._date_toggle.isChecked() else "",
            version=self._version_value(),
        )

    def output_directory(self) -> Path:
        text = self._dir_edit.text().strip()
        return Path(text) if text else Path.home()

    def base_name(self) -> str:
        """渲染后的文件名主体（不含扩展名）。"""
        return render_filename(self._template, self.fields())

    def target_path(self) -> Path:
        """当前期望的输出路径（不做重名递增）。"""
        return self.output_directory() / self.output_filename()

    def output_filename(self) -> str:
        """当前模板与格式渲染出的完整客户可见文件名。"""
        return f"{self.base_name()}{self._suffix()}"

    def build_options(self, output_path: str | Path | None = None) -> ExportOptions:
        return ExportOptions(
            output_path=Path(output_path) if output_path is not None else self.target_path(),
            fmt=str(self._format_combo.currentData()),
            level=int(self._level_combo.currentData()),
            password=self._output_password or None,
            stage_dir=self.session.stage_dir,
        )

    def set_temporary_archive(self, path: str | Path) -> None:
        self._temporary_card.set_archive(path, password=self._output_password or None)
        self._temporary_button.setText(tr("重新生成临时包"))
        if self.isVisible():
            fade_in(self._temporary_card, COMFORTABLE.duration_panel)

    def recovery_draft(self):
        draft = {
            KEY_NAMING_PROJECT: self._project_edit.text(),
            KEY_NAMING_REQUIREMENT: self._requirement_edit.text(),
            KEY_NAMING_CONTENT: self._content_edit.text(),
            KEY_ACTIVE_TEMPLATE: self._settings.value(KEY_ACTIVE_TEMPLATE, ""),
            KEY_OUTPUT_DIR_AUTO: self._output_dir_auto(),
        }
        draft[KEY_OUTPUT_DIR] = self._dir_edit.text()
        draft[KEY_OUTPUT_FORMAT] = self._format_combo.currentData()
        draft[KEY_OUTPUT_LEVEL] = self._level_combo.currentData()
        draft[KEY_NAMING_TEMPLATE] = self._template
        draft[KEY_NAMING_VERSION_MODE] = self._version_mode()
        draft[KEY_NAMING_VERSION] = self._version_value()
        draft[KEY_NAMING_DATE_MODE] = "today" if self._date_toggle.isChecked() else "off"
        return draft, bool(self._output_password or self._needs_password)

    def restore_draft(self, draft, encrypted):
        self._needs_password = encrypted
        if encrypted:
            self._password_button.setText(tr("重新设置密码…"))
        self._content_edited = True
        for key in self._settings.values:
            value = draft.get(key)
            if isinstance(value, (str, int, bool)):
                self._settings.set_value(key, value)
        self.reload_settings()

    def _confirm_encryption(self):
        if self._needs_password:
            self._prompt_output_password()
        return not self._needs_password

    def draft_signature(self):
        return (self.target_path(), self._format_combo.currentData(),
                self._level_combo.currentData(), self._encryption_revision)

    def mark_temporary_archive_stale(self) -> None:
        self.draft_changed.emit()
        self._temporary_card.mark_stale()

    def clear_temporary_archive(self) -> None:
        self._temporary_card.clear_archive()
        self._temporary_button.setText(tr("生成临时包"))

    def refresh_from_session(self, *, invalidate_temporary: bool = False) -> None:
        """源包或目标结构变化后刷新内容标识建议与体积估算。"""
        if invalidate_temporary:
            self.mark_temporary_archive_stale()
        if not self._content_edited and not self._content_edit.text().strip():
            suggestion = suggest_content_tag(self.session.source_names)
            if suggestion:
                self._content_edit.setText(suggestion)
        self.stop_estimate()
        summary = self.session.root.summary()
        self._export_button.setEnabled(self.session.has_content)
        self._temporary_button.setEnabled(self.session.has_content)
        self._estimated_file_count = summary.files
        self._estimate_error = ""
        self._estimated_size = summary.archive_bytes
        self._estimating = bool(summary.disk)
        if self._estimating and not getattr(self, "suspended", False):
            self._scan_timer.start(120)
        self._apply_auto_output_dir()
        self._update_preview()

    def stop_estimate(self):
        self._scan_timer.stop()
        self._scan_cancel.set()

    def _scan_disk(self):
        self._scan_cancel = Event()
        task = _DiskEstimate(self.session.root.summary().disk, self._scan_cancel)
        task.result.ready.connect(self._disk_estimated, Qt.ConnectionType.QueuedConnection)
        QThreadPool.globalInstance().start(task)

    def _disk_estimated(self, token, count, size, error=""):
        if token is not self._scan_cancel or token.is_set():
            return
        self._estimated_file_count += count
        self._estimate_error = error
        self._estimated_size += size
        self._estimating = False
        self._update_preview()

    def reload_settings(self) -> None:
        """设置页改动后重读输出目录 / 格式 / 级别 / 命名模板与五个命名字段。

        已打开的标签页在设置对话框确认后必须走这里，否则导出栏会继续沿用旧值
        （PLAN 6.6 问题 3）。
        """
        template = str(self._settings.value(KEY_NAMING_TEMPLATE, DEFAULT_TEMPLATE) or DEFAULT_TEMPLATE)
        if template != self._template:
            self.mark_temporary_archive_stale()
        self._template = template
        dir_value = str(self._settings.value(KEY_OUTPUT_DIR, "") or "").strip()
        if dir_value:
            self._dir_edit.setText(dir_value)
        self._select_data(self._format_combo, self._settings.value(KEY_OUTPUT_FORMAT, "zip"), "zip")
        self._select_data(
            self._level_combo,
            self._settings.value(KEY_OUTPUT_LEVEL, DEFAULT_LEVEL, int),
            DEFAULT_LEVEL,
        )
        values = self._settings_fields()
        for name, edit in self._fields().items():
            if edit.text() != values[name]:
                edit.setText(values[name])
        self._date_toggle.setChecked(values["date_mode"] != "off")
        previous_version = self._version_value()
        self._set_version(values["version"], values["version_mode"])
        if self._version_value() != previous_version:
            self.mark_temporary_archive_stale()
        self._refresh_auto_date()
        self._templates = self._load_templates()
        self._refresh_template_combo()
        self._apply_auto_output_dir()
        self._update_preview()

    def edit_template(self) -> None:
        hint = tr("可用字段：") + " ".join(f"{{{name}}}" for name in TEMPLATE_FIELDS)
        text, ok = QInputDialog.getText(
            self, tr("命名模板"), tr("模板（{0}）：", hint), QLineEdit.EchoMode.Normal, self._template
        )
        if not ok:
            return
        template = text.strip() or DEFAULT_TEMPLATE
        changed = template != self._template
        self._template = template
        self._settings.set_value(KEY_NAMING_TEMPLATE, self._template)
        self._mark_custom()
        if changed:
            self.mark_temporary_archive_stale()
        self._update_preview()

    # ---- 模板库（PLAN 6.6 新增 3）-------------------------------------
    def apply_template(self, name: str) -> bool:
        """套用名为 ``name`` 的模板：命名模板串 + 五个命名字段一起替换。"""
        entry = next((item for item in self._templates if item["name"] == name), None)
        if entry is None:
            return False
        changed = self._template != str(entry.get("template") or DEFAULT_TEMPLATE)
        changed = changed or any(
            edit.text() != str(entry.get(key) or "") for key, edit in self._fields().items()
        )
        if changed:
            self.mark_temporary_archive_stale()
        self._applying_template = True
        try:
            self._template = str(entry.get("template") or DEFAULT_TEMPLATE)
            self._settings.set_value(KEY_NAMING_TEMPLATE, self._template)
            values = {key: str(entry.get(key) or "") for key in TEMPLATE_KEYS if key != "name"}
            for key, edit in self._fields().items():
                edit.setText(values.get(key, ""))
            self._date_toggle.setChecked(entry.get("date_mode") != "off")
            self._refresh_auto_date()
            previous_version = self._version_value()
            self._set_version(entry.get("version"), entry.get("version_mode"))
            if self._version_value() != previous_version:
                self.mark_temporary_archive_stale()
            self._store_naming_modes()
            self._settings.set_value(KEY_ACTIVE_TEMPLATE, name)
            index = self._template_combo.findData(name)
            if index >= 0:
                self._template_combo.setCurrentIndex(index)
        finally:
            self._applying_template = False
        self._update_preview()
        self.draft_changed.emit()
        return True

    def save_template(self, name: str) -> bool:
        """把当前命名设置保存为模板 ``name``（同名覆盖）。"""
        cleaned = name.strip()
        if not cleaned:
            return False
        entry = self.current_template_entry(cleaned)
        for index, item in enumerate(self._templates):
            if item["name"] == cleaned:
                self._templates[index] = entry
                break
        else:
            self._templates.append(entry)
        self._settings.set_value(KEY_ACTIVE_TEMPLATE, cleaned)
        self._persist_templates()
        self._refresh_template_combo()
        return True

    def current_template_entry(self, name: str) -> dict:
        """当前命名设置快照，结构即 JSON 存储结构。"""
        fields = self.fields()
        return {
            "name": name.strip(),
            "template": self._template,
            "project": fields.project,
            "requirement": fields.requirement,
            "content": fields.content,
            "date_mode": "today" if self._date_toggle.isChecked() else "off",
            "version_mode": self._version_mode(),
            "version": fields.version,
        }

    def rename_template(self, old: str, new: str) -> bool:
        cleaned = new.strip()
        if not cleaned or cleaned == old:
            return False
        if any(item["name"] == cleaned for item in self._templates):
            return False
        entry = next((item for item in self._templates if item["name"] == old), None)
        if entry is None:
            return False
        entry["name"] = cleaned
        if str(self._settings.value(KEY_ACTIVE_TEMPLATE, "") or "") == old:
            self._settings.set_value(KEY_ACTIVE_TEMPLATE, cleaned)
        self._persist_templates()
        self._refresh_template_combo()
        return True

    def delete_template(self, name: str) -> bool:
        remaining = [item for item in self._templates if item["name"] != name]
        if len(remaining) == len(self._templates):
            return False
        self._templates = remaining or [self._default_template_entry()]
        if str(self._settings.value(KEY_ACTIVE_TEMPLATE, "") or "") == name:
            self._settings.set_value(KEY_ACTIVE_TEMPLATE, "")
        self._persist_templates()
        self._refresh_template_combo()
        return True

    def save_current_to_template(self) -> None:
        name = self._template_combo.currentData()
        if name is None:
            self.prompt_save_template()
            return
        self.save_template(str(name))

    def prompt_save_template(self) -> None:
        current = str(self._template_combo.currentData() or "")
        name, ok = QInputDialog.getText(
            self, tr("另存为模板"), tr("模板名称："), QLineEdit.EchoMode.Normal, current
        )
        if ok:
            self.save_template(name)

    def prompt_rename_template(self) -> None:
        current = str(self._template_combo.currentData() or "")
        if not current:
            return
        name, ok = QInputDialog.getText(
            self, tr("重命名模板"), tr("新名称："), QLineEdit.EchoMode.Normal, current
        )
        if ok and not self.rename_template(current, name):
            QMessageBox.warning(self, tr("重命名模板"), tr("模板名为空或已被其他模板占用。"))

    def prompt_delete_template(self) -> None:
        current = str(self._template_combo.currentData() or "")
        if not current:
            return
        answer = QMessageBox.question(self, tr("删除模板"), tr("确定删除模板「{0}」？", current))
        if answer == QMessageBox.StandardButton.Yes:
            self.delete_template(current)

    # ---- 内部：模板 --------------------------------------------------
    def _on_template_selected(self, index: int) -> None:
        name = self._template_combo.itemData(index)
        self._act_rename_template.setEnabled(name is not None)
        self._act_delete_template.setEnabled(name is not None)
        if self._applying_template:
            return
        if name is None:
            self._settings.set_value(KEY_ACTIVE_TEMPLATE, "")
            return
        self.apply_template(str(name))

    def _on_field_changed(self) -> None:
        """命名字段被改动 ⇒ 当前内容已不再等于所选模板，退回「（自定义）」。"""
        self.mark_temporary_archive_stale()
        if not self._applying_template:
            self._mark_custom()

    def _mark_custom(self) -> None:
        if self._template_combo.currentData() is None:
            return
        self._applying_template = True
        try:
            self._template_combo.setCurrentIndex(0)
            self._settings.set_value(KEY_ACTIVE_TEMPLATE, "")
        finally:
            self._applying_template = False

    def _settings_fields(self) -> dict[str, str]:
        return {
            "project": str(self._settings.value(KEY_NAMING_PROJECT, "") or ""),
            "requirement": str(self._settings.value(KEY_NAMING_REQUIREMENT, "") or ""),
            "content": str(self._settings.value(KEY_NAMING_CONTENT, "") or ""),
            "date_mode": str(self._settings.value(KEY_NAMING_DATE_MODE, "today")),
            "version_mode": str(self._settings.value(KEY_NAMING_VERSION_MODE, "")),
            "version": str(self._settings.value(KEY_NAMING_VERSION, "v1") or ""),
        }

    def _default_template_entry(self) -> dict:
        """模板库为空时用旧的 naming/* 键造一条「默认」条目，保证往来兼容。"""
        entry = self._settings_fields()
        entry["name"] = tr(DEFAULT_TEMPLATE_NAME)
        entry["template"] = str(
            self._settings.value(KEY_NAMING_TEMPLATE, DEFAULT_TEMPLATE) or DEFAULT_TEMPLATE
        )
        return {key: str(entry.get(key, "") or "") for key in TEMPLATE_KEYS}

    def _load_templates(self) -> list[dict]:
        raw = self._settings.value(KEY_TEMPLATES, "")
        entries: list[dict] = []
        if raw:
            try:
                parsed = json.loads(str(raw))
            except (TypeError, ValueError):
                parsed = None
            if isinstance(parsed, list):
                for item in parsed:
                    if isinstance(item, dict) and str(item.get("name") or "").strip():
                        entry = {key: str(item.get(key, "") or "") for key in TEMPLATE_KEYS}
                        # A date saved by an older version always means "use today".
                        entry["date_mode"] = "off" if entry["date_mode"] == "off" else "today"
                        entries.append(entry)
        return entries or [self._default_template_entry()]

    def _persist_templates(self) -> None:
        self._settings.set_value(
            KEY_TEMPLATES, json.dumps(self._templates, ensure_ascii=False)
        )

        self.templates_changed.emit()

    def refresh_library(self):
        self._templates = self._load_templates()
        active = self._template_combo.currentData()
        if active and self.current_template_entry(active) not in self._templates:
            self._settings.set_value(KEY_ACTIVE_TEMPLATE, "")
        self._refresh_template_combo()

    def _refresh_template_combo(self) -> None:
        active = str(self._settings.value(KEY_ACTIVE_TEMPLATE, "") or "")
        self._applying_template = True
        try:
            self._template_combo.clear()
            self._template_combo.addItem(tr(CUSTOM_TEMPLATE_LABEL), None)
            for entry in self._templates:
                self._template_combo.addItem(entry["name"], entry["name"])
            index = self._template_combo.findData(active) if active else 0
            self._template_combo.setCurrentIndex(max(0, index))
        finally:
            self._applying_template = False

    # ---- 内部 -------------------------------------------------------
    def _version_mode(self) -> str:
        key = self._version_combo.currentData()
        return key if key in ("none", "custom") else "preset"

    def _version_value(self) -> str:
        mode = self._version_mode()
        if mode == "custom":
            return self._version_items.custom_text.strip()
        return "" if mode == "none" else self._version_combo.currentText()

    def _set_version(self, value: object, mode: object) -> None:
        text = str(value or "")
        preset = next((item for item in VERSION_CHOICES if item.lower() == text.lower()), None)
        if mode not in ("none", "custom"):
            mode = "custom" if text and not preset else "preset"
        with QSignalBlocker(self._version_combo):
            self._version_items.custom_text = text if mode == "custom" else ""
            self._version_combo.setCurrentIndex(self._version_combo.findData(
                (preset or "v1") if mode == "preset" else mode))
            self._sync_version_editor()

    def _sync_version_editor(self) -> None:
        combo = self._version_combo
        custom = self._version_mode() == "custom"
        with QSignalBlocker(combo):
            combo.setEditable(custom)
            if custom:
                combo.setCompleter(None)
                combo.lineEdit().setPlaceholderText(tr("自定义版本"))
                combo.lineEdit().setAccessibleName(tr("自定义版本"))
                combo.lineEdit().setToolTip(tr("自定义版本"))
                combo.setEditText(self._version_items.custom_text)

    def _on_version_selected(self) -> None:
        self._sync_version_editor()
        self._on_version_changed()

    def _on_custom_version_edited(self, text: str) -> None:
        if self._version_mode() == "custom" and self._version_items.custom_text != text:
            self._version_items.custom_text = text
            self._on_version_changed()

    def _store_naming_modes(self) -> None:
        self._settings.set_value(KEY_NAMING_DATE_MODE, "today" if self._date_toggle.isChecked() else "off")
        self._settings.set_value(KEY_NAMING_VERSION_MODE, self._version_mode())
        self._settings.set_value(KEY_NAMING_VERSION, self._version_value())

    def _on_version_changed(self) -> None:
        self._store_naming_modes()
        self._on_field_changed()
        self._update_preview()

    def _focus_custom_version(self) -> None:
        if self._version_mode() == "custom":
            self._version_combo.setFocus()
            self._version_combo.lineEdit().selectAll()

    def _update_date_icon(self) -> None:
        enabled = self._date_toggle.isChecked()
        self._date_toggle.setText(tr("含日期") if enabled else tr("无日期"))
        self._date_toggle.setToolTip(tr("从文件名中移除今日日期") if enabled else tr("在文件名中加入今日日期"))
        self._date_edit.setToolTip(self._date_toggle.text())
        self._date_button.setAccessibleName(self._date_toggle.toolTip())
        self._date_toggle.setIcon(design_icon(
            "calendar_checkmark" if enabled else "calendar_cancel", self._date_button.iconSize().width(),
            self._palette.accent_edge if enabled else self._palette.text_secondary))

    def _on_date_toggled(self) -> None:
        self._update_date_icon()
        self._settings.set_value(KEY_NAMING_DATE_MODE, "today" if self._date_toggle.isChecked() else "off")
        self._on_field_changed()
        self._refresh_auto_date()
        self._update_preview()

    def _refresh_auto_date(self) -> None:
        today = NamingFields.today().date
        if self._date_edit.text() != today:
            self._date_edit.setText(today)
            if self._date_toggle.isChecked():
                self.mark_temporary_archive_stale()
                self._update_preview()

    def _field(self, key: str, caption: str, default: str = "") -> QLineEdit:
        edit = QLineEdit(str(self._settings.value(key, default) or default))
        edit.setMinimumWidth(COMFORTABLE.control_height + COMFORTABLE.space_sm)
        edit.setToolTip(caption)
        edit.setAccessibleName(caption)
        edit.setClearButtonEnabled(True)
        edit.textChanged.connect(lambda _text, k=key, e=edit: self._settings.set_value(k, e.text()))
        return edit

    def _fields(self) -> dict[str, QLineEdit]:
        return {
            "project": self._project_edit,
            "requirement": self._requirement_edit,
            "content": self._content_edit,
        }

    def _suffix(self) -> str:
        fmt_value = str(self._format_combo.currentData())
        for value, suffix in FORMATS:
            if value == fmt_value:
                return suffix
        return ".zip"

    @staticmethod
    def _select_data(combo: QComboBox, want, fallback) -> None:
        index = combo.findData(want)
        if index < 0:
            index = combo.findData(fallback)
        combo.setCurrentIndex(max(0, index))

    def _on_dir_text_edited(self, _text: str) -> None:
        """用户手动键入输出目录 ⇒ 关闭「跟随源包目录」的自动行为。"""
        self._settings.set_value(KEY_OUTPUT_DIR_AUTO, False)

    def _on_dir_changed(self) -> None:
        self._settings.set_value(KEY_OUTPUT_DIR, self._dir_edit.text().strip())
        self._update_preview()

    def _output_dir_auto(self) -> bool:
        value = self._settings.value(KEY_OUTPUT_DIR_AUTO, DEFAULT_OUTPUT_DIR_AUTO)
        if isinstance(value, bool):
            return value
        if isinstance(value, str):
            return value.strip().lower() in {"1", "true", "yes", "on"}
        return bool(value)

    def _apply_auto_output_dir(self) -> None:
        """输出目录默认跟随首个源包所在目录；用户指定过之后不再覆盖。"""
        if not self._output_dir_auto() or not self.session.sources:
            return
        first = next(iter(self.session.sources.values()))
        self._dir_edit.setText(str(Path(first.archive_path).parent))

    def _on_format_changed(self) -> None:
        self._settings.set_value(KEY_OUTPUT_FORMAT, str(self._format_combo.currentData()))
        self.mark_temporary_archive_stale()
        self._update_preview()

    def _on_level_changed(self) -> None:
        self._settings.set_value(KEY_OUTPUT_LEVEL, int(self._level_combo.currentData()))
        self.mark_temporary_archive_stale()

    def _on_content_edited(self, _text: str) -> None:
        self._content_edited = True

    def _prompt_directory(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, tr("选择输出文件夹"), str(self.output_directory()))
        if chosen:
            self._dir_edit.setText(chosen)
            self._settings.set_value(KEY_OUTPUT_DIR_AUTO, False)
            self._on_dir_changed()

    def _prompt_output_password(self) -> None:
        password, ok = QInputDialog.getText(
            self,
            tr("设置输出密码"),
            tr("输入密码；留空可关闭输出加密："),
            QLineEdit.EchoMode.Password,
        )
        if not ok:
            return
        if password:
            confirm, confirmed = QInputDialog.getText(
                self,
                tr("确认输出密码"),
                tr("再次输入密码："),
                QLineEdit.EchoMode.Password,
            )
            if not confirmed:
                return
            if confirm != password:
                QMessageBox.warning(self, tr("密码不一致"), tr("两次输入的输出密码不一致。"))
                return
        if self._needs_password and not password:
            if QMessageBox.question(self, tr("设置输出密码"), tr("恢复前已启用加密。确认改为明文导出？"),
                                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                    QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
                return
        self._needs_password = False
        if password != self._output_password:
            self._encryption_revision += 1
        self._output_password = password
        self._password_button.setText(tr("已加密") if password else tr("密码…"))
        self._password_button.setToolTip(
            tr("输出密码已启用；点击可更改或清除")
            if password else tr("设置仅在当前会话内保存的输出密码")
        )
        self.mark_temporary_archive_stale()

    def _update_path_text(self) -> None:
        self._path_field.set_target(self.target_path())

    def _update_preview(self) -> None:
        target = self.target_path()
        self._path_field.set_target(target)
        pieces = [
            tr("{0} · 约 {1}", fmt.count_label(self._estimated_file_count, tr("个文件")), fmt.human_size(self._estimated_size))
        ]
        if self._estimating:
            pieces = [tr("正在统计文件…")]
        elif self._estimate_error:
            pieces = [self._estimate_error]
        self._path_field.set_estimate(pieces[0] if self.session.has_content else "")
        exists = target.exists()
        if exists:
            pieces.append(tr("已存在同名文件，导出时会要求确认"))
        self._path_field.set_conflict(exists)
        self._path_field.setToolTip(str(target) + "\n" + " · ".join(pieces))

    def request_export(self) -> None:
        """校验当前输入并发起导出；菜单 / 快捷键也走这里。"""
        self._refresh_auto_date()
        if not self.session.has_content:
            QMessageBox.information(self, tr("还不能导出"), tr("目标结构还是空的，先从源包拖入要交付的内容。"))
            return
        directory = self.output_directory()
        if not str(directory).strip():
            QMessageBox.warning(self, tr("输出目录无效"), tr("请先选择输出文件夹。"))
            return
        try:
            directory.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            QMessageBox.warning(self, tr("输出目录不可用"), tr("无法创建输出文件夹：\n{0}", exc))
            return
        if not self._confirm_encryption():
            return
        self.export_requested.emit(self.build_options())
        self._update_preview()

    def request_temporary_export(self) -> None:
        """临时导出只校验内容，不读取或创建普通输出目录。"""
        self._refresh_auto_date()
        if not self.session.has_content:
            QMessageBox.information(self, tr("还不能生成"), tr("目标结构还是空的，先从源包拖入要交付的内容。"))
            return
        if self._confirm_encryption():
            self.temporary_export_requested.emit()
