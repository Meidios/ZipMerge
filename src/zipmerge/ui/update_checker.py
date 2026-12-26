"""Asynchronous signed Meidios update checks and user-initiated installer downloads."""

from __future__ import annotations

import hashlib
import os
import threading
from pathlib import Path

from PySide6.QtCore import QObject, QStandardPaths, QTimer, Qt, QThreadPool, Signal, Slot
from PySide6.QtNetwork import QNetworkAccessManager
from PySide6.QtWidgets import QApplication, QMessageBox

from zipmerge.i18n import tr
from .. import __version__
from ..core.updates import (
    GITHUB_API, MAX_GITHUB, MAX_METADATA, Release, build_policy,
    check_release, github_installer, github_manifest, is_upgrade,
)
from ..platform.installer import open_installer
from ..platform.update_handoff import prepare
from ..update_transport import InvalidResponse, get
from .update_storage import Transfer, copy_verified
from ..util.settings import (
    KEY_LAST_RUN_VERSION,
    KEY_UPDATE_AUTO,
    KEY_UPDATE_CACHED_VERSION,
    KEY_UPDATE_CLEANUP_PENDING,
    KEY_UPDATE_SKIPPED,
    KEY_UPDATE_SOURCE,
)
from .help_dialogs import HistoryDialog, UpdateOffer


class _Verification(QObject):
    finished = Signal(object, bool)

    def __init__(self, path, asset, sources=()):
        super().__init__()
        self.path, self.asset = path, asset
        self.stream = None
        self.sources = sources
        self.cancelled = threading.Event()
        self.error = ""
        self.ticket = None
        self.install = None

    def run(self):
        try:
            valid = self._valid_cache()
            if not valid:
                for source in self.sources:
                    if copy_verified(source, self.path, self.asset, self.cancelled):
                        valid = self._valid_cache()
                        break
        except (OSError, ValueError) as exc:
            self.error = tr("无法保存安装包：{0}", exc)
            valid = False
        if valid and self.install:
            try:
                self.ticket = prepare(self.path, self.install, self.cancelled)
            except (OSError, ValueError, RuntimeError) as exc:
                self.error = tr("无法启动更新助手：{0}", exc)
        if self.cancelled.is_set() and self.ticket:
            self.ticket.finish(False)
            self.ticket = None
        self.finished.emit(self, valid)

    def _valid_cache(self):
        try:
            self.stream = open_installer(self.path)
            if (os.fstat(self.stream.fileno()).st_size == self.asset.size
                    and hashlib.file_digest(self.stream, "sha256").hexdigest() == self.asset.sha256):
                return True
        except OSError:
            pass
        if self.stream:
            self.stream.close()
            self.stream = None
        return False


class UpdateChecker(QObject):
    install_requested = Signal()
    install_verified = Signal(object)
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
        self._writer = None
        self._cancelled = False
        self._confirmed = False
        self._purpose = None
        self._manual = False
        self._mirrors = ("cos",)
        self._source = None
        self._generation = 0
        self._request_id = 0
        self._warning = ""

    @property
    def busy(self):
        return self.state in ("checking", "downloading", "verifying", "saving", "stopping", "restarting")

    @property
    def downloading(self):
        return self.state == "downloading"

    @property
    def cache_path(self):
        version = self.release.version if self.release else __version__
        return self._cache_dir() / f"ZipMerge-Setup-{version}.exe"

    @staticmethod
    def _cache_dir():
        cache = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.CacheLocation)
        if not cache:
            raise OSError(tr("无法定位更新缓存目录。"))
        return Path(cache) / "updates" / "zipmerge" / "stable"

    def _cleanup_update_cache(self, attempt=0):
        """Remove the installer only after this process has confirmed the upgrade.

        Inno Setup can still hold its executable briefly while it starts the new
        application. Keep the intent in QSettings and retry in the background so
        a short Windows file lock cannot leave the package behind forever.
        """
        if self.closed or self.settings.value(KEY_UPDATE_CLEANUP_PENDING, "") != __version__:
            return
        version = self.settings.value(KEY_UPDATE_CACHED_VERSION, "")
        if version != __version__:
            self.settings.set_value(KEY_UPDATE_CLEANUP_PENDING, "")
            self.settings.sync()
            return
        try:
            root = self._cache_dir()
            package = root / f"ZipMerge-Setup-{version}.exe"
            package.unlink(missing_ok=True)
            package.with_suffix(".json").unlink(missing_ok=True)
            (root / f"ZipMergeUpdater-{version}.exe").unlink(missing_ok=True)
        except OSError:
            if attempt < 40:
                QTimer.singleShot(250, lambda: self._cleanup_update_cache(attempt + 1))
            return
        self.settings.set_value(KEY_UPDATE_CACHED_VERSION, "")
        self.settings.set_value(KEY_UPDATE_CLEANUP_PENDING, "")
        self.settings.sync()

    def source_changed(self, source):
        if self._source in (None, source) or self.closed:
            return
        if self.busy and not (self.state == "checking" or
                              self.state == "verifying" and self._purpose == "cache"):
            return  # An explicitly confirmed transfer keeps its signed target.
        self._generation += 1
        self._source = None
        self.release = None
        self._mirrors = ()
        if self._verification:
            self._verification.cancelled.set()
        if self._cancel_request:
            self._cancel_request()
        self._transition("idle", tr("更新来源已更改，请重新检查。"))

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
        if self.state in ("ready", "blocked"):
            return tr("重启更新")
        if self.state in ("saving", "stopping", "restarting"):
            return self.status
        if self.state == "failed":
            return tr("重新下载")
        if self.state == "available":
            return tr("发现新版本")
        return ""

    def activate(self):
        if self.closed or self.busy or not self.release:
            return
        if self.state in ("ready", "blocked", "available", "failed"):
            # The title-bar capsule is the automatic-check handoff. It must
            # show the same signed release notes as a manual check before any
            # installer bytes are requested.
            self._offer(self.release)

    def cancel_download(self):
        if self.downloading and self._writer:
            self._cancelled = True
            self._writer.cancelled.set()
            if self._cancel_request:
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
        self._request_id += 1
        request_id = self._request_id

        def finished(error, cancelled):
            if request_id == self._request_id:
                self._cancel_request = None
            done(error, cancelled or self.closed)

        self._cancel_request = get(self.network, url, limit, consume, finished, asset=asset)

    def check(self, *, manual=False, inline=False, source=None):
        if self.closed or self.busy or self.policy is None:
            return
        if not manual and (self._startup_checked or not self.settings.value(KEY_UPDATE_AUTO, True, bool)):
            return
        self._confirmed = False
        self._startup_checked = True
        self.release = None
        self._manual = manual
        self._transition("checking", tr("正在检查签名更新清单…"))
        if manual and not inline:
            self.window.statusBar().showMessage(self.status)
        source = source or self.settings.value(KEY_UPDATE_SOURCE, "auto")
        self._source = source
        self._warning = ""
        generation = self._generation
        pending = [source] if source in ("cos", "github") else ["cos", "github"]
        results, errors = {}, []
        self._mirrors = ()

        def fetch():
            name = pending.pop(0)
            github = name == "github"
            data = bytearray()

            def checked(error, cancelled):
                if self.closed or generation != self._generation:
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
            if errors:
                self._warning = tr("部分来源检查失败：{0}", " / ".join(errors))
            if phase != "available":
                text = (tr("当前版本 {0}，没有可用的新版本。", __version__) if phase == "current"
                        else tr("更新清单版本低于当前版本，已忽略。"))
                if self._warning:
                    text = tr("已检查的来源没有新版。{0}", self._warning)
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
        text = tr("ZipMerge {0} 已发布，当前版本为 {1}。", self.release.version, __version__)
        self._transition("available", (text + " " + self._warning).strip())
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
        try:
            path = self.cache_path
        except OSError as exc:
            self._transition("failed", str(exc))
            return
        self._purpose = purpose
        self._transition("verifying", tr("正在校验 ZipMerge {0}…", self.release.version))
        sources = []
        if purpose in ("reuse", "cache") and self.settings.value(KEY_UPDATE_CACHED_VERSION) == self.release.version:
            sources.append(path.with_name("ZipMerge-Setup.exe"))
        if purpose == "reuse":
            downloads = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DownloadLocation)
            if downloads:
                sources.append(Path(downloads) / path.name)
        self._verification = _Verification(path, self.release.installer, sources)
        if purpose == "install":
            self._verification.install = self.release
        self._verification.generation = self._generation
        self._verification.finished.connect(self._verified, Qt.ConnectionType.QueuedConnection)
        QThreadPool.globalInstance().start(self._verification.run)

    @Slot(object, bool)
    def _verified(self, job, valid):
        if job is self._verification:
            self._verification = None
        try:
            if not self.closed and job.generation == self._generation:
                self._complete_verification(valid, job)
            elif job.ticket:
                job.ticket.finish(False)
        finally:
            if job.stream:
                job.stream.close()

    def _complete_verification(self, valid, job):
        if not valid:
            if self.settings.value(KEY_UPDATE_CACHED_VERSION) == self.release.version:
                self.settings.set_value(KEY_UPDATE_CACHED_VERSION, "")
            if job.error:
                self._transition("failed", job.error)
            elif self._purpose == "reuse":
                self._transfer(self.release, self._mirrors)
            elif self._purpose == "cache":
                self._available()
            else:
                self._transition("failed", tr("安装包不完整或 SHA-256 校验不一致，未启动安装。"))
            return
        self.settings.set_value(KEY_UPDATE_CACHED_VERSION, self.release.version)
        if self._purpose == "install":
            if job.error or not job.ticket:
                self._transition("blocked", job.error or tr("更新助手已退出。"))
            elif not self._trusted(self.release):
                job.ticket.finish(False)
            else:
                self.install_verified.emit(job.ticket)
            return
        self._transition("ready", tr("ZipMerge {0} 已就绪。", self.release.version))
        if self._purpose == "cache" and self._manual:
            self._offer(self.release)
        elif self._confirmed:
            self.install_requested.emit()

    def verify_for_install(self):
        if not self.closed and self.release:
            self._verify("install")

    def _offer(self, release: Release):
        parent = self._parent_window()
        cached = self.state in ("ready", "blocked")
        dialog = UpdateOffer(parent, release, __version__, cached=cached)
        dialog.exec()
        if self.closed or release is not self.release:
            return
        if dialog.choice == "skip":
            self.settings.set_value(KEY_UPDATE_SKIPPED, release.version)
            self.release = None
            self._transition("idle", "")
        elif dialog.choice == "update" and self._trusted(release):
            self._confirmed = True
            if cached:
                self.install_requested.emit()
            else:
                self._download(release, manual=True)
            if self.busy and parent is not self.window and parent.property("settingsDialog"):
                parent.reject()

    def startup(self):
        if self.closed:
            return
        previous = self.settings.value(KEY_LAST_RUN_VERSION, "")
        upgraded = is_upgrade(previous, __version__)
        self.settings.set_value(KEY_LAST_RUN_VERSION, __version__)
        if upgraded and self.settings.value(KEY_UPDATE_CACHED_VERSION) == __version__:
            self.settings.set_value(KEY_UPDATE_CLEANUP_PENDING, __version__)
        self.settings.sync()
        self._cleanup_update_cache()
        if upgraded:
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
        if self._confirmed:
            self._verify("reuse")
        else:
            self._transfer(release, self._mirrors)

    def _transfer(self, release, mirrors):
        asset = release.installer
        try:
            job = self._writer = Transfer(self.cache_path, asset)
        except OSError as exc:
            self._transition("failed", str(exc))
            return
        self._cancelled = False
        job.finished.connect(self._written, Qt.ConnectionType.QueuedConnection)
        self.progress = 0
        github = mirrors[0] == "github"
        name = "GitHub" if github else tr("腾讯云")
        self._transition("downloading", name + " · " + tr("正在下载 ZipMerge {0}…", release.version))
        job.mirrors = mirrors

        def write(block):
            if job.cancelled.is_set():
                return
            job.blocks.put_nowait(block)
            job.received += len(block)
            percent = job.received * 100 // asset.size
            if percent != self.progress:
                self.progress = percent
                self.state_changed.emit()

        write.can_read = job.can_read

        def finish(error, cancelled):
            if job is not self._writer:
                return
            if not cancelled and not error and not self.closed:
                self._transition("verifying", tr("正在校验 ZipMerge {0}…", release.version))
            job.finish(error, cancelled)

        url = github_installer(release.version) if github else asset.url
        QThreadPool.globalInstance().start(job.run)
        self._get(url, asset.size, write, finish, asset=True)

    @Slot(str)
    def _written(self, local_error):
        job, self._writer = self._writer, None
        if self.closed:
            return
        if self._cancelled:
            self._confirmed = False
            self._transition("available", tr("下载已取消。"))
        elif local_error:
            if self._cancel_request:
                self._cancel_request()
            self._transition("failed", local_error)
        elif job.error:
            if (len(job.mirrors) > 1 and not isinstance(job.error, InvalidResponse)
                    and self._trusted(self.release)):
                self._transfer(self.release, job.mirrors[1:])
            else:
                self._transition("failed", job.error)
        elif job.cancelled.is_set():
            self._confirmed = False
            self._transition("available", tr("下载已取消。"))
        else:
            self._verify("download")

    def shutdown(self):
        self.closed = True
        if self._verification:
            self._verification.cancelled.set()
        if self._writer:
            self._writer.cancelled.set()
        if self._cancel_request is not None:
            self._cancel_request(shutdown=True)
