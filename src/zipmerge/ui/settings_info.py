"""Guide, updates, feedback and project details inside Settings."""

import math
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QIODevice, QSaveFile, QSize, QStandardPaths, Qt, QUrl
from PySide6.QtGui import QDesktopServices, QIcon
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton, QScrollArea, QSizePolicy,
    QVBoxLayout, QWidget,
)

from .. import __version__
from ..core.updates import HOMEPAGE
from ..i18n import tr
from ..util.delivery_log import delivery_log
from ..util.paths import asset_path
from ..util.settings import KEY_UPDATE_AUTO, KEY_UPDATE_SOURCE
from .design.icons import glyph, github_icon
from .design.tokens import COMFORTABLE as M
from .design.widgets import ParagraphLabel, WrappingRow
from .help_dialogs import ReleaseHistory
from .shortcuts import display_keys


def page_layout(page):
    layout = QVBoxLayout(page)
    layout.setContentsMargins(M.space_md, M.space_md, M.space_md, M.space_md)
    layout.setSpacing(M.settings_card_gap)
    return layout


def heading(text, variant="subtitle"):
    label = QLabel(text)
    label.setProperty("variant", variant)
    label.setWordWrap(True)
    return label


def card(layout, title, symbol=None, *, variant="subtitle"):
    frame = QFrame()
    frame.setProperty("role", "infoCard")
    body = QVBoxLayout(frame)
    body.setContentsMargins(M.space_lg, M.settings_card_gap, M.space_lg, M.settings_card_gap)
    body.setSpacing(M.space_sm)
    if title:
        row = QHBoxLayout()
        if symbol:
            mark = QLabel(glyph(symbol, M.nav_icon))
            mark.setProperty("role", "sectionIcon")
            row.addWidget(mark)
        row.addWidget(heading(title, variant), 1)
        body.addLayout(row)
    layout.addWidget(frame)
    return body


class GuidePage(QWidget):
    def __init__(self, bindings):
        super().__init__()
        layout = page_layout(self)
        overview = card(layout, tr("从源包到交付包"))
        overview.addWidget(ParagraphLabel(tr("把音效和语音素材放进同一会话，整理成 SFX 和 VO 两个目录，再导出一个 ZIP。")))
        self.hints = []
        for title, symbol, description, commands in (
            (tr("添加素材"), "folder_open", tr("点击「添加压缩包」或把 ZIP、7z、RAR 拖进窗口。把源包中的条目拖到「目标结构」；散文件和文件夹也可以直接拖入。"), ("add",)),
            (tr("整理目标结构"), "folder", tr("新建文件夹，移动、复制或重命名条目。第一次全选会选择当前目录的内容，再按一次会选择整棵树。所有整理操作都在会话中完成，源压缩包保持原样。"), ("new_folder", "rename", "batch", "select_all")),
            (tr("预览素材"), "eye", tr("在目标结构中选中文件即可预览。音频和视频使用播放按钮或当前播放快捷键，视频全屏时按 Esc 返回。"), ("play",)),
            (tr("命名与导出"), "export", tr("选择输出目录和格式，填写命名字段，核对文件名后点击「导出」。也可以生成临时包，从文件卡片拖到资源管理器或支持文件拖入的应用。"), ("export", "extract")),
        ):
            body = card(layout, title, symbol)
            body.addWidget(ParagraphLabel(description))
            hints = ParagraphLabel()
            body.addWidget(hints)
            self.hints.append((hints, commands))
        layout.addStretch()
        self.refresh(bindings)

    def refresh(self, bindings):
        from .shortcuts import commands
        names = {cmd.id: cmd.name.rstrip("…") for cmd in commands()}
        for label, identifiers in self.hints:
            text = "　 ·　".join(f"{names[key]}  {display_keys(bindings[key])}" for key in identifiers if bindings[key])
            label.setText(text)
            label.setVisible(bool(text))


class UpdatesPage(QScrollArea):
    def __init__(self, checker, settings):
        super().__init__()
        self.checker = checker
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        body = QWidget()
        body.setProperty("role", "settingsPage")
        layout = page_layout(body)
        top = card(layout, tr("软件更新"), "arrow_sync")
        self.check = QPushButton(tr("检查更新"))
        top.addLayout(WrappingRow.widgets(ParagraphLabel(tr("当前版本 {0}", __version__), variant="body"), self.check))
        self.source = QComboBox()
        self.source.addItem(tr("自动选择"), "auto")
        self.source.addItem(tr("腾讯云"), "cos")
        self.source.addItem("GitHub", "github")
        self.source.setCurrentIndex(max(0, self.source.findData(settings.value(KEY_UPDATE_SOURCE, "auto"))))
        self.source.setAccessibleName(tr("更新来源"))
        self.source.setEnabled(checker.policy is not None)
        top.addLayout(WrappingRow.widgets(ParagraphLabel(tr("更新来源")), self.source))
        top.addWidget(ParagraphLabel(tr("Meidios 签名更新 · Windows x64 · 正式版")))
        self.status = ParagraphLabel()
        top.addWidget(self.status)
        self.check.clicked.connect(lambda: checker.check(manual=True, inline=True, source=self.source.currentData()))
        checker.status_changed.connect(self.set_status)
        self.action = QPushButton()
        self.action.clicked.connect(self._activate)
        top.addWidget(self.action)
        checker.state_changed.connect(self._refresh_action)
        self.set_status(checker.status)
        self._refresh_action()
        self.auto = QCheckBox(tr("启动时检查（保存后生效）"))
        self.auto.setChecked(settings.value(KEY_UPDATE_AUTO, True, bool))
        self.auto.setEnabled(checker.policy is not None)
        top.addWidget(self.auto)
        history = card(layout, tr("更新记录"), variant="historyTitle")
        self.history = ReleaseHistory()
        self.history.notes.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Ignored)
        history.addWidget(self.history, 1)
        layout.setStretch(layout.count() - 1, 1)
        self.setWidget(body)
        self.history.notes.document().documentLayout().documentSizeChanged.connect(self.fit_notes)
        self.history.versions.currentIndexChanged.connect(lambda: self.verticalScrollBar().setValue(0))

    def _activate(self):
        if self.checker.downloading:
            self.checker.cancel_download()
        else:
            self.checker.activate(manual=True)

    def _refresh_action(self):
        checker = self.checker
        self.check.setEnabled(checker.policy is not None and not checker.busy)
        self.check.setText(tr("正在检查…") if checker.state == "checking" else tr("检查更新"))
        self.action.setVisible(bool(checker.action_label()) and checker.state != "verifying")
        if checker.downloading:
            self.action.setText(tr("取消下载") + " · " + checker.action_label())
        elif checker.state == "available" and checker.release.installer:
            self.action.setText(tr("立即下载"))
        else:
            self.action.setText(checker.action_label())

    def set_status(self, text):
        self.status.setText(text)
        self.status.setVisible(bool(text))

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        self.fit_notes()

    def fit_notes(self, *_args):
        if not hasattr(self, "history"):
            return
        notes = self.history.notes
        compact = self.viewport().height() < round(380 * self.fontInfo().pixelSize() / M.font_body)
        policy = Qt.ScrollBarPolicy.ScrollBarAlwaysOff if compact else Qt.ScrollBarPolicy.ScrollBarAsNeeded
        notes.setVerticalScrollBarPolicy(policy)
        height = math.ceil(notes.document().size().height()) + 2 * notes.frameWidth() + M.space_sm
        notes.setMinimumHeight(height if compact else M.control_height)
        notes.setMaximumHeight(height if compact else 16777215)


def write_diagnostics(path, archives=()):
    for archive in archives:
        delivery_log.observe("report.snapshot", archive)
    data = delivery_log.report().encode("utf-8")
    out = QSaveFile(str(path))
    if not out.open(QIODevice.OpenModeFlag.WriteOnly) or out.write(data) != len(data) or not out.commit():
        raise OSError(out.errorString())


class FeedbackPage(QWidget):
    def __init__(self, theme, archives):
        super().__init__()
        self.archives = archives
        self.directory = Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppLocalDataLocation)) / "logs"
        layout = page_layout(self)
        service = card(layout, None)
        channel = QWidget()
        row = QHBoxLayout(channel)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(M.space_md)
        self.mark = QLabel()
        row.addWidget(self.mark)
        description = QVBoxLayout()
        description.setSpacing(M.space_xs)
        description.addWidget(heading("GitHub Issues"))
        description.addWidget(ParagraphLabel(tr("在 ZipMerge 的问题区报告故障或提出建议。")))
        row.addLayout(description, 1)
        self.issues = QPushButton(tr("前往 GitHub Issues"))
        self.issues.clicked.connect(self.open_issues)
        service.addLayout(WrappingRow.widgets(channel, self.issues))
        logs = card(layout, tr("本机诊断日志"), "document")
        logs.addWidget(ParagraphLabel(tr("遇到临时包生成或拖出问题时，可保存本次运行的诊断记录，再自行选择是否附到反馈中。")))
        path = QLineEdit(str(self.directory))
        path.setReadOnly(True)
        path.setAccessibleName(tr("日志目录"))
        path.setToolTip(str(self.directory))
        logs.addWidget(path)
        self.save_log = QPushButton(tr("保存诊断日志"))
        self.open_log = QPushButton(tr("打开日志目录"))
        self.save_log.clicked.connect(self.save)
        self.open_log.clicked.connect(self.open_directory)
        actions = QHBoxLayout()
        actions.addStretch()
        actions.addLayout(WrappingRow.widgets(self.save_log, self.open_log))
        logs.addLayout(actions)
        self.message = ParagraphLabel()
        layout.addWidget(self.message)
        layout.addStretch()
        self.theme = theme
        theme.changed.connect(self.refresh_icon)
        self.refresh_icon()

    def refresh_icon(self, *_args):
        size = M.settings_service_icon
        self.mark.setPixmap(github_icon(size, self.theme.palette().text_primary).pixmap(QSize(size, size), self.devicePixelRatioF()))

    def open_issues(self):
        self.message.setText("" if QDesktopServices.openUrl(QUrl(HOMEPAGE + "/issues/new/choose"))
                             else tr("无法打开 GitHub Issues，请检查默认浏览器。"))

    def open_directory(self):
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
            if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.directory))):
                raise OSError(tr("无法打开日志目录，请检查目录权限。"))
            self.message.setText("")
        except OSError as exc:
            self.message.setText(str(exc))

    def save(self):
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
            name = datetime.now().strftime("ZipMerge-%Y%m%d-%H%M%S-%f.json")
            write_diagnostics(self.directory / name, self.archives())
            self.message.setText(tr("已将 {0} 保存到日志目录。", name))
        except OSError as exc:
            self.message.setText(tr("无法保存诊断日志：{0}", exc))


class ProjectLink(QPushButton):
    def sizeHint(self):  # noqa: N802
        return self.layout().sizeHint() if self.layout() else super().sizeHint()

    def minimumSizeHint(self):  # noqa: N802
        return self.layout().minimumSize() if self.layout() else super().minimumSizeHint()

    def heightForWidth(self, width):  # noqa: N802
        return self.layout().heightForWidth(width)


class AboutPage(QWidget):
    def __init__(self):
        super().__init__()
        layout = page_layout(self)
        header = QHBoxLayout()
        logo = QLabel()
        size = QSize(56, 56)
        logo.setPixmap(QIcon(str(asset_path("icons", "ZipMerge.ico"))).pixmap(size, self.devicePixelRatioF()))
        header.addWidget(logo, 0, Qt.AlignmentFlag.AlignTop)
        titles = QVBoxLayout()
        titles.addWidget(heading("ZipMerge", "title"))
        titles.addWidget(ParagraphLabel(tr("在一个窗口里整理多个压缩包，预览素材，再导出一个交付包。")))
        titles.addWidget(ParagraphLabel(tr("版本 {0} · Windows x64 · 作者 MEI", __version__)))
        header.addLayout(titles, 1)
        layout.addLayout(header)
        line = QFrame()
        line.setProperty("role", "separator")
        line.setFixedHeight(1)
        layout.addWidget(line)
        self.home = ProjectLink()
        self.home.setProperty("role", "projectLink")
        self.home.setAccessibleName(tr("GitHub 主页"))
        self.home.setToolTip(HOMEPAGE)
        row = QHBoxLayout(self.home)
        row.setContentsMargins(M.space_md, M.space_sm, M.space_md, M.space_sm)
        details = QVBoxLayout()
        details.setSpacing(M.space_xs)
        details.addWidget(heading(tr("GitHub 主页")))
        details.addWidget(ParagraphLabel(tr("查看 ZipMerge 的项目介绍、源代码和最新版本。")))
        row.addLayout(details, 1)
        row.addWidget(heading("github.com", "link"))
        row.addWidget(heading(glyph("ic_fluent_open_16_regular", M.icon_sm), "linkIcon"))
        for label in self.home.findChildren(QLabel):
            label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        policy = QSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        policy.setHeightForWidth(True)
        self.home.setSizePolicy(policy)
        self.home.clicked.connect(self.open_home)
        layout.addWidget(self.home)
        self.message = ParagraphLabel()
        layout.addWidget(self.message)
        layout.addStretch()

    def open_home(self):
        self.message.setText("" if QDesktopServices.openUrl(QUrl(HOMEPAGE)) else tr("无法打开项目主页，请检查默认浏览器。"))
