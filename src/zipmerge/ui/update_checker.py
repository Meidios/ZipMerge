"""Asynchronous signed Meidios update checks and user-initiated installer downloads."""

from __future__ import annotations

import hashlib
import os
import tempfile
from pathlib import Path

from PySide6.QtCore import QObject, QStandardPaths, Qt, QThreadPool, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices
from PySide6.QtNetwork import QNetworkAccessManager
from PySide6.QtWidgets import QApplication, QMessageBox

from zipmerge.i18n import tr
from .. import __version__
from ..core.updates import (
    GITHUB_API, MAX_GITHUB, MAX_METADATA, InstallerDigest, Release, build_policy,
    check_release, github_installer, github_manifest, is_upgrade,
)
from ..platform.installer import open_installer
from ..update_transport import get
from ..util.settings import KEY_LAST_RUN_VERSION, KEY_UPDATE_AUTO, KEY_UPDATE_SOURCE, KEY_UPDATE_CACHED_VERSION, KEY_UPDATE_SKIPPED
from .help_dialogs import HistoryDialog, UpdateOffer


class _Verification(QObject):
    finished = Signal(bool)

    def __init__(self, path, asset):
        super().__init__()
        self.path, self.asset = path, asset
        self.stream = None

    def run(self):
        try:
            self.stream = open_installer(self.path)
            valid = (os.fstat(self.stream.fileno()).st_size == self.asset.size
                     and hashlib.file_digest(self.stream, "sha256").hexdigest() == self.asset.sha256)
        except OSError:
            valid = False
        self.finished.emit(valid)


class UpdateChecker(QObject):
    install_requested = Signal()
    install_verified = Signal()
    state_changed = Signal()
    status_changed = Signal(str)

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.settings = window.settings
        self.network = QNetworkAccessManager(self)
        self._cancel_request = None
        self.closed = False
        self.check_action = None
        self.auto_action = None
        self._startup_checked = False
        try:
            self.policy = build_policy()
            if self.policy:
                self.policy.version(__version__)
        except (ValueError, TypeError, OSError):
            self.policy = None
        self.status = "" if self.policy else tr("此版本未配置有效的签名更新源，在线更新已停用。")
        self.state = "idle"
        self.release: Release | None = None
        self.progress = 0
        self._verification = None
        self._handoff = None
        self._purpose = None
        self._manual = False
        self._mirrors = ("cos",)
        self._prompt_timer = QTimer(self)
        self._prompt_timer.setSingleShot(True)
        self._prompt_timer.timeout.connect(self._offer_install)

    @property
    def busy(self):
        return self.state in ("checking", "downloading", "verifying")

    @property
    def downloading(self):
        return self.state == "downloading"

    @property
    def cache_path(self):
        cache = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.CacheLocation)
        return Path(cache) / "updates" / "zipmerge" / "stable" / "ZipMerge-Setup.exe"

    def _transition(self, state, text):
        self.state = state
        if self.check_action is not None:
            self.check_action.setEnabled(self.policy is not None and not self.busy)
        self._status(text)
        self.state_changed.emit()

    def action_label(self):
        if self.downloading:
            return tr("下载中 {0}%", self.progress)
        if self.state == "verifying":
            return tr("正在校验")
        if self.state == "ready":
            return tr("重启更新")
        if self.state == "failed":
            return tr("重新下载")
        if self.state == "available":
            return tr("发现新版本")
        return ""

    def activate(self, *, manual=False):
        if self.closed or self.busy or not self.release:
            return
        if self.state == "ready":
            self._prompt_timer.stop()
            self.install_requested.emit()
        elif self.state in ("available", "failed"):
            self._download(self.release, manual=manual)

    def cancel_download(self):
        if self.downloading and self._cancel_request:
            self._cancel_request()

    def _status(self, text):
        self.status = text
        self.status_changed.emit(text)

    def _parent_window(self):
        modal = QApplication.activeModalWidget()
        if modal is not None and self.window.isAncestorOf(modal):
            return modal
        return self.window

    def add_menu(self, menu):
        self.check_action = menu.addAction(tr("检查更新…"))
        self.check_action.triggered.connect(lambda: self.check(manual=True))
        auto = menu.addAction(tr("启动时检查更新"))
        self.auto_action = auto
        if self.policy is None:
            for action in (self.check_action, auto):
                action.setEnabled(False)
                action.setToolTip(self.status)
        auto.setCheckable(True)
        auto.setChecked(self.settings.value(KEY_UPDATE_AUTO, True, bool))
        auto.toggled.connect(lambda enabled: self.settings.set_value(KEY_UPDATE_AUTO, enabled))

    def _get(self, url, limit, consume, done, *, asset=False):
        def finished(error, cancelled):
            self._cancel_request = None
            done(error, cancelled or self.closed)

        self._cancel_request = get(self.network, url, limit, consume, finished, asset=asset)

    def check(self, *, manual=False, inline=False, source=None):
        if self.closed or self.busy or self.policy is None:
            return
        if not manual and (self._startup_checked or not self.settings.value(KEY_UPDATE_AUTO, True, bool)):
            return
        self._startup_checked = True
        self._prompt_timer.stop()
        self.release = None
        self._manual = manual
        self._transition("checking", tr("正在检查签名更新清单…"))
        if manual and not inline:
            self.window.statusBar().showMessage(self.status)
        source = source or self.settings.value(KEY_UPDATE_SOURCE, "auto")
        pending = [source] if source in ("cos", "github") else ["cos", "github"]
        results, errors = {}, []
        self._mirrors = ()

        def fetch():
            name = pending.pop(0)
            github = name == "github"
            data = bytearray()

            def checked(error, cancelled):
                if self.closed:
                    return
                if cancelled:
                    if manual and not inline:
                        self.window.statusBar().clearMessage()
                    self._transition("idle", tr("检查已取消。"))
                    return
                if not error:
                    try:
                        raw = github_manifest(bytes(data)) if github else bytes(data)
                        results[name] = check_release(raw, __version__, self.policy)
                    except (ValueError, OSError, RecursionError):
                        error = tr("更新清单签名无效或与当前产品不匹配。")
                if error:
                    errors.append(("GitHub" if github else tr("腾讯云")) + " · " + error)
                if pending:
                    fetch()
                else:
                    complete()

            if github:
                self._get(GITHUB_API, MAX_GITHUB, data.extend, checked)
            else:
                self._get(self.policy.base + "latest.json", MAX_METADATA, data.extend, checked)

        def complete():
            if manual and not inline:
                self.window.statusBar().clearMessage()
            if results:
                phase, release = max(results.values(), key=lambda pair: self.policy.version(pair[1].version))
                mirrors = tuple(k for k, (_, r) in results.items() if r.version == release.version)
                if any(results[k][1].installer != release.installer for k in mirrors):
                    errors[:] = [tr("两个来源的同版安装包不一致，已停止更新。")]
                else:
                    self._mirrors = mirrors
            if not self._mirrors:
                self._transition("idle", tr("无法检查更新：{0}", " / ".join(errors)))
                if manual and not inline:
                    self._error(self.status)
                return
            if phase != "available":
                text = (tr("当前版本 {0}，没有可用的新版本。", __version__) if phase == "current"
                        else tr("更新清单版本低于当前版本，已忽略。"))
                self._transition("idle", text)
                if manual and not inline:
                    self.window.statusBar().showMessage(text, 8000)
                return
            if not manual and (not self.settings.value(KEY_UPDATE_AUTO, True, bool)
                               or self.settings.value(KEY_UPDATE_SKIPPED, "") == release.version):
                self._transition("idle", "")
                return
            self.release = release
            if self.settings.value(KEY_UPDATE_CACHED_VERSION) == release.version:
                self._verify("cache")
            else:
                self._available()

        fetch()

    def _available(self):
        self._transition("available", tr("ZipMerge {0} 已发布，当前版本为 {1}。", self.release.version, __version__))
        if self._manual:
            self._offer(self.release)

    def _trusted(self, release):
        # Compare with the exact signed response held by the host. A new check
        # invalidates even a previous offer with the same version number.
        if self.policy is not None and release is not None and release is self.release:
            try:
                phase, verified = check_release(release.raw, __version__, self.policy)
                if phase == "available" and verified == release:
                    return True
            except (OSError, ValueError, RecursionError):
                pass
        self.release = None
        self._transition("idle", tr("更新目标已失效，请重新检查更新。"))
        return False

    def _verify(self, purpose):
        if not self._trusted(self.release):
            return
        self._transition("verifying", tr("正在校验 ZipMerge {0}…", self.release.version))
        self._purpose = purpose
        self._verification = _Verification(self.cache_path, self.release.installer)
        self._verification.finished.connect(self._verified, Qt.ConnectionType.QueuedConnection)
        QThreadPool.globalInstance().start(self._verification.run)

    @Slot(bool)
    def _verified(self, valid):
        job, self._verification = self._verification, None
        try:
            if not self.closed:
                self._complete_verification(valid, job)
        finally:
            if job.stream:
                job.stream.close()

    def _complete_verification(self, valid, job):
        if not valid:
            self.settings.set_value(KEY_UPDATE_CACHED_VERSION, "")
            if self._purpose == "cache":
                self._available()
            else:
                self._transition("failed", tr("安装包不完整或 SHA-256 校验不一致，未启动安装。"))
            return
        self.settings.set_value(KEY_UPDATE_CACHED_VERSION, self.release.version)
        self._transition("ready", tr("ZipMerge {0} 已就绪。", self.release.version))
        if self._purpose == "install":
            self._handoff = job
            try:
                self.install_verified.emit()
            finally:
                self._handoff = None
        elif self._manual:
            self._offer_install()

    def _offer_install(self):
        if self.closed or self.state != "ready":
            return
        parent = self._parent_window()
        if parent is not self.window and not parent.property("settingsDialog"):
            self._prompt_timer.start(250)
            return
        box = QMessageBox(QMessageBox.Icon.Information, tr("ZipMerge 更新"), self.status, parent=parent)
        install = box.addButton(tr("立即安装"), QMessageBox.ButtonRole.AcceptRole)
        later = box.addButton(tr("稍后安装"), QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(later)
        box.exec()
        if box.clickedButton() is install:
            self.activate()

    def verify_for_install(self):
        if self.state == "ready" and not self.closed:
            self._verify("install")

    def launch_installer(self):
        job = self._handoff
        if (not self.closed or self.state != "ready" or not job or not self._trusted(self.release)
                or job.asset != self.release.installer or job.path != self.cache_path):
            return
        self._handoff = None
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(job.path))):
            self._error(tr("已验证安装包，但无法启动安装向导：{0}", self.cache_path))

    def _offer(self, release: Release):
        dialog = UpdateOffer(self._parent_window(), release, __version__)
        dialog.exec()
        if self.closed:
            return
        if dialog.choice == "skip":
            self.settings.set_value(KEY_UPDATE_SKIPPED, release.version)
            self.release = None
            self._transition("idle", "")
        elif dialog.choice == "update":
            self._download(release, manual=True)

    def startup(self):
        if self.closed:
            return
        previous = self.settings.value(KEY_LAST_RUN_VERSION, "")
        self.settings.set_value(KEY_LAST_RUN_VERSION, __version__)
        self.settings.sync()
        if is_upgrade(previous, __version__):
            HistoryDialog(self.window, previous).exec()
        self.check()

    def _error(self, message):
        self._status(message)
        box = QMessageBox(QMessageBox.Icon.Warning, tr("ZipMerge 更新"), message, parent=self._parent_window())
        box.setTextFormat(Qt.TextFormat.PlainText)
        box.addButton(tr("关闭"), QMessageBox.ButtonRole.RejectRole)
        box.exec()

    def _download(self, release, *, manual=False):
        if self.closed or self.busy or not self._trusted(release):
            return
        self._manual = manual
        self.release = release
        self._transfer(release, self._mirrors)

    def _transfer(self, release, mirrors):
        asset = release.installer
        path = self.cache_path
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            out = tempfile.NamedTemporaryFile(dir=path.parent, suffix=".part", delete=False)
        except OSError as exc:
            self._transition("failed", tr("无法保存安装包：{0}", exc))
            return
        self.progress = 0
        github = mirrors[0] == "github"
        name = "GitHub" if github else tr("腾讯云")
        self._transition("downloading", name + " · " + tr("正在下载 ZipMerge {0}…", release.version))
        digest = InstallerDigest(asset)

        def write(block):
            digest.update(block)
            if out.write(block) != len(block):
                raise OSError(tr("无法写入安装包。"))
            percent = digest.received * 100 // asset.size
            if percent != self.progress:
                self.progress = percent
                self.state_changed.emit()

        def finish(error, cancelled):
            retry = bool(error) and not cancelled and len(mirrors) > 1
            part = Path(out.name)
            try:
                out.close()
                if not cancelled and not error and not digest.valid():
                    error = tr("安装包不完整或 SHA-256 校验不一致，未启动安装。")
                if not cancelled and not error:
                    # Preserve Mark of the Web before exposing any executable name.
                    if os.name == "nt":
                        Path(str(part) + ":Zone.Identifier").write_bytes(b"[ZoneTransfer]\r\nZoneId=3\r\n")
                    os.replace(part, path)
            except OSError as exc:
                error = tr("无法保存安装包：{0}", exc)
            finally:
                try:
                    part.unlink(missing_ok=True)
                except OSError:
                    error = tr("无法清理未完成的下载。")
            if self.closed:
                return
            if retry and self._trusted(release):
                self._transfer(release, mirrors[1:])
            elif error:
                self._transition("failed", error)
            elif cancelled:
                self._transition("available", tr("下载已取消。"))
            else:
                self._verify("download")

        url = github_installer(release.version) if github else asset.url
        self._get(url, asset.size, write, finish, asset=True)

    def shutdown(self):
        self.closed = True
        self._prompt_timer.stop()
        if self._cancel_request is not None:
            self._cancel_request(shutdown=True)
