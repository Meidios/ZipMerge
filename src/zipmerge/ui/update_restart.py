"""Two-phase UI shutdown. Do not wait for background work on the Qt thread."""

import time

from PySide6.QtCore import QObject, QThreadPool, QTimer
from PySide6.QtWidgets import QApplication

from ..core.file_state import scans_stopped
from ..i18n import tr
from ..util.settings import KEY_UPDATE_WORKSPACE
from .export_runner import ProgressDialog


class UpdateRestart(QObject):
    timeout = 30

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.checker = window.updates
        self.timer = QTimer(self)
        self.timer.setInterval(30)
        self.timer.timeout.connect(self.poll)
        self.dialog = None
        self.snapshot = None
        self.ticket = None
        self.interrupted = False

    def request(self):
        if self.snapshot is not None:
            return
        self.snapshot = self.window._session_snapshot()
        self.checker.verify_for_install()

    def state_changed(self):
        if self.snapshot is not None and self.checker.state in ("failed", "idle", "blocked"):
            self.snapshot = None
            self.window.statusBar().showMessage(self.checker.status, 8000)

    def _phase(self, state, message):
        self.checker._transition(state, message)
        self.dialog.set_progress(0, message)
        self.dialog._bar.setAccessibleName(message)
        self.deadline = time.monotonic() + self.timeout

    def begin(self, ticket):
        self.ticket = ticket
        window = self.window
        if self.snapshot != window._session_snapshot():
            self.abort(tr("工作区已变化，请重新确认更新。"))
            return
        modal = QApplication.activeModalWidget()
        if modal is not None and not callable(getattr(modal, "request_cancel", None)):
            self.abort(tr("请先关闭当前对话框，再重启更新。"))
            return
        if window.recovery is None or window.recovery.closed:
            self.abort(tr("工作区恢复不可用，已中止更新。"))
            return
        self.dialog = ProgressDialog(window, title=tr("重启更新"))
        self.dialog._bar.setRange(0, 0)
        self.dialog.cancel_requested.connect(self.cancel)
        self._phase("saving", tr("正在保存工作区…"))
        self.dialog.show()
        try:
            self.saved = window.recovery.checkpoint()
        except Exception as exc:
            self.abort(tr("保存恢复记录失败：{0}", exc))
            return
        self.timer.start()

    def _interrupt(self):
        self.interrupted = True
        self._phase("stopping", tr("正在停止后台任务并重启…"))
        for tab in self.window._workspaces():
            tab.export_bar.suspended = True
            tab.export_bar.stop_estimate()
            tab.session.stop_import_scans()
            tab.preview_panel.interrupt()
        # Includes the non-modal drag progress dialog and modal archive jobs.
        self.foreground = [widget for widget in QApplication.topLevelWidgets()
                           if widget is not self.dialog and widget.isVisible()
                           and callable(getattr(widget, "request_cancel", None))]
        for widget in self.foreground:
            widget.request_cancel()

    def _stopped(self):
        for widget in self.foreground:
            try:
                if widget.isVisible():
                    return False
            except RuntimeError:
                continue  # The owning task already destroyed its dialog.
        return (scans_stopped() and not QThreadPool.globalInstance().activeThreadCount()
                and all(tab.preview_panel.stopped() for tab in self.window._workspaces()))

    def poll(self):
        try:
            self._advance()
        except Exception as exc:
            self.abort(tr("无法完成更新准备：{0}", exc))

    def _advance(self):
        window = self.window
        if not self.ticket.alive():
            self.abort(tr("更新助手已退出。"))
        elif time.monotonic() >= self.deadline:
            self.abort(tr("保存工作区或停止任务超时，已中止更新。"))
        elif self.snapshot != window._session_snapshot():
            self.abort(tr("工作区已变化，请重新确认更新。"))
        elif self.checker.state == "saving":
            if self.saved.done():
                self.index = self.saved.result()
                self._interrupt()
        elif self.checker.state == "stopping":
            if not self._stopped():
                return
            if QApplication.activeModalWidget() is not self.dialog:
                self.abort(tr("请先关闭当前对话框，再重启更新。"))
                return
            window._save_window_layout()
            window.settings.set_value(KEY_UPDATE_WORKSPACE, self.index)
            if not window.settings.sync():
                self.abort(tr("无法保存更新恢复状态。"))
                return
            self._phase("restarting", tr("正在重启并安装更新…"))
        elif self.checker.state == "restarting":
            if not self._stopped() or QApplication.activeModalWidget() is not self.dialog:
                self.abort(tr("工作区已变化，请重新确认更新。"))
                return
            self.timer.stop()
            self._dismiss()
            window._closing_for_update = True
            try:
                if not window.close():
                    self.abort(tr("更新已取消。"))
                    return
            finally:
                window._closing_for_update = False
            self.ticket = None
            self.snapshot = None

    def commit(self):
        return (self.checker.state == "restarting" and self.ticket is not None and self.ticket.alive()
                and self.snapshot == self.window._session_snapshot()
                and self.ticket.finish(True))

    def _dismiss(self):
        if self.dialog:
            self.dialog.accept()
            self.dialog.deleteLater()
            self.dialog = None

    def cancel(self):
        self.abort(tr("更新已取消。"))

    def abort(self, reason):
        self.timer.stop()
        if self.ticket:
            self.ticket.finish(False)
            self.ticket = None
        self.snapshot = None
        self._dismiss()
        window = self.window
        window.settings.set_value(KEY_UPDATE_WORKSPACE, "")
        window.settings.sync()
        if window.recovery and window.recovery.suspended:
            window.recovery.resume()
        if self.interrupted:
            for tab in window._workspaces():
                tab.session.resume_import_scans()
                tab.export_bar.suspended = False
                tab.export_bar.refresh_from_session()
                tab.preview_panel.resume()
            self.interrupted = False
        self.checker._transition("blocked", reason)
        window.statusBar().showMessage(reason, 8000)
