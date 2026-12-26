"""Schedule per-tab recovery without keeping passwords or materialized files."""

import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import astuple
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import QObject, QTimer, QStandardPaths, Signal
from PySide6.QtWidgets import QFileDialog, QMessageBox

from zipmerge.i18n import tr
from .. import __version__
from ..core.file_state import FileState
from ..core.imports import archive_display_name
from ..core.nodes import NodeKind
from ..core.recovery import RecoveryStore, capture, restore_tree
from ..core.session import MergeSession, SourceArchive
from ..engine import ArchiveCancelled
from ..util.settings import KEY_UPDATE_WORKSPACE
from .archive_loader import load_archive_listings, unlock_archive
from .export_runner import _scan


class SessionRecovery(QObject):
    failed = Signal(str)

    def __init__(self, window, folder=None):
        super().__init__(window)
        self.window = window
        if folder is None:
            folder = Path(QStandardPaths.writableLocation(
                QStandardPaths.StandardLocation.AppLocalDataLocation)) / "Recovery"
        self.store = RecoveryStore(folder)
        self.writer = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ZipMerge-recovery")
        self.failed.connect(self._warn)
        self.closed = False
        self.suspended = False

    def _warn(self, message):
        self.window.statusBar().showMessage(tr("保存恢复记录失败：{0}", message), 10000)

    def attach(self, tab, key=None):
        tab.recovery_key = key or uuid4().hex
        tab.recovery_timers = []
        for interval in (2000, 30000):
            timer = QTimer(tab)
            timer.setSingleShot(True)
            timer.setInterval(interval)
            timer.timeout.connect(lambda: self.save(tab))
            tab.recovery_timers.append(timer)
        tab.export_bar.draft_changed.connect(lambda: self.schedule(tab))
        tab.changed.connect(self.schedule)

    def schedule(self, tab):
        if self.closed or self.suspended or not tab.recovery_key:
            return
        idle, limit = tab.recovery_timers
        idle.start()
        if not limit.isActive():
            limit.start()

    def _submit(self, operation, *args):
        def work():
            try:
                operation(*args)
            except Exception as exc:
                self.failed.emit(str(exc))

        self.writer.submit(work)

    def save(self, tab):
        if self.closed or self.suspended or not tab.recovery_key:
            return
        for timer in tab.recovery_timers:
            timer.stop()
        if tab.dirty:
            draft, encrypted = tab.export_bar.recovery_draft()
            record = capture(tab.session, draft, encrypted)
            self._submit(self.store.write, tab.recovery_key, record)
        else:
            self._submit(self.store.discard, tab.recovery_key)

    def finish(self, tab):
        if tab.recovery_key:
            for timer in tab.recovery_timers:
                timer.stop()
            self._submit(self.store.discard, tab.recovery_key)
            tab.recovery_key = None

    def checkpoint(self):
        """Serialize behind any earlier autosaves. Propagate every write failure."""
        self.suspended = True
        records = []
        for tab in self.window._workspaces():
            for timer in tab.recovery_timers:
                timer.stop()
            draft, encrypted = tab.export_bar.recovery_draft()
            record = capture(tab.session, draft, encrypted)
            records.append((tab.recovery_key, record, tab.dirty))
        index = json.dumps({
            "target": self.window.updates.release.version,
            "active": self.window.current_tab().recovery_key,
            "tabs": [[key, dirty] for key, _, dirty in records],
        })

        def write():
            for key, record, _ in records:
                self.store.write(key, record)
            return index

        return self.writer.submit(write)

    def resume(self):
        self.suspended = False
        for tab in self.window._workspaces():
            self.schedule(tab)

    def shutdown(self):
        self.closed = True
        self.writer.shutdown(wait=True)

    def _resume_update(self, keys):
        settings = self.window.settings
        saved = settings.value(KEY_UPDATE_WORKSPACE, "")
        if not saved:
            return
        settings.set_value(KEY_UPDATE_WORKSPACE, "")
        settings.sync()
        try:
            index = json.loads(saved)
            tabs = index["tabs"]
            if not isinstance(tabs, list) or not all(
                    isinstance(row, list) and len(row) == 2 and isinstance(row[0], str)
                    and isinstance(row[1], bool) for row in tabs):
                return
        except (TypeError, KeyError, ValueError, RecursionError):
            return
        active = None
        placeholder = self.window.current_tab()
        for key, dirty in tabs:
            if key not in keys:
                continue
            keys.remove(key)
            try:
                record = self.store.load(key)
                tab = self.restore(key, record, placeholder=placeholder)
                if tab is None:
                    continue
                placeholder = None
                if not dirty and not record["encrypted"]:
                    tab._exported_revision = tab.session.undo.revision
                    tab._exported_draft = tab.export_bar.draft_signature()
                    tab._update_label()
                if key == index.get("active"):
                    active = tab
            except ArchiveCancelled:
                continue  # Preserve the record for a later interactive recovery.
            except Exception as exc:
                QMessageBox.warning(self.window, tr("无法恢复会话"), str(exc))
        if active is not None:
            self.window._tabs.setCurrentWidget(active)
        if index.get("target") != __version__:
            self.window.statusBar().showMessage(tr("上次更新未完成，已保留安装包，可重新检查更新。"), 15000)

    def offer(self):
        keys = self.store.keys()
        self._resume_update(keys)
        for key in keys:
            try:
                record = self.store.load(key)
            except ValueError as exc:
                if QMessageBox.question(self.window, tr("恢复会话"), str(exc) + "\n" +
                                        tr("丢弃这份恢复记录？"), QMessageBox.StandardButton.Yes |
                                        QMessageBox.StandardButton.No, QMessageBox.StandardButton.No
                                        ) == QMessageBox.StandardButton.Yes:
                    self._submit(self.store.discard, key)
                continue
            box = QMessageBox(self.window)
            box.setWindowTitle(tr("恢复会话"))
            box.setText(tr("上次退出时有未完成的会话：{0}", record["name"]))
            restore = box.addButton(tr("恢复"), QMessageBox.ButtonRole.AcceptRole)
            box.addButton(tr("稍后处理"), QMessageBox.ButtonRole.RejectRole)
            discard = box.addButton(tr("丢弃"), QMessageBox.ButtonRole.DestructiveRole)
            box.setDefaultButton(restore)
            box.exec()
            if box.clickedButton() is discard:
                self._submit(self.store.discard, key)
            elif box.clickedButton() is restore:
                try:
                    self.restore(key, record)
                except ArchiveCancelled:
                    continue
                except Exception as exc:
                    QMessageBox.warning(self.window, tr("无法恢复会话"), str(exc))

    def _locate(self, raw, directory=False):
        path = Path(raw)
        available = path.is_dir() if directory else path.is_file()
        if available:
            return path
        title = tr("重新定位：{0}", path.name)
        if directory:
            chosen = QFileDialog.getExistingDirectory(self.window, title)
        else:
            chosen, _ = QFileDialog.getOpenFileName(self.window, title)
        if not chosen:
            raise ArchiveCancelled(tr("操作已取消"))
        return Path(chosen)

    def _confirm(self, path):
        return QMessageBox.question(self.window, tr("检查来源"),
                                    tr("来源已变化，使用当前文件恢复？\n{0}", path)
                                    ) == QMessageBox.StandardButton.Yes

    def _sources(self, record):
        sources = {}
        for key, info in record["sources"].items():
            path = self._locate(info["path"])
            state = FileState.read(path)
            if list(astuple(state)) != info["state"] and not self._confirm(path):
                raise ArchiveCancelled(tr("操作已取消"))
            locked = info["locked"]
            if not locked:
                loaded, failures, cancelled = load_archive_listings(self.window, [(str(path), None)])
                if cancelled:
                    raise ArchiveCancelled(tr("操作已取消"))
                if failures:
                    raise failures[0][1]
                _, listing, password = loaded[0]
                locked = listing.has_encrypted_entries
            if locked:
                unlocked = unlock_archive(self.window, path)
                if not unlocked:
                    raise ArchiveCancelled(tr("操作已取消"))
                _, listing, password = unlocked
            sources[key] = SourceArchive(key, path, archive_display_name(path), listing, password, state)
        return sources

    def restore(self, key, record, *, placeholder=False):
        sources = self._sources(record)
        folders = {row[4] for row in record["nodes"] if row[3] == NodeKind.DISK_DIR.value}
        paths = {raw: self._locate(raw, raw in folders) for raw in record["disk"]}
        session = MergeSession(record["name"], temp_root=self.window._temp_root)
        try:
            changed = _scan(self.window, lambda cancel: restore_tree(session, record, sources, paths, cancel))
            if any(not self._confirm(path) for path in changed):
                session.close()
                return
        except Exception:
            session.close()
            raise
        initial = self.window.current_tab()
        tab = self.window.new_tab(session=session, recovery_key=key)
        tab.export_bar.restore_draft(record["draft"], record["encrypted"])
        tab.source_panel.refresh()
        tab.refresh_views()
        tab._update_label()
        self.schedule(tab)
        if (initial and not initial.session.has_content and not initial.session.sources
                and (placeholder is False or initial is placeholder)):
            self.window._close_tab(self.window._tabs.indexOf(initial))
        return tab
