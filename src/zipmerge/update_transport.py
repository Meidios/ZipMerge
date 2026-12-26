"""Bounded HTTPS transport shared by the desktop client and headless probe."""

import http.client
import queue
import socket
import ssl
import threading
import time
from urllib.parse import urlsplit

from PySide6.QtCore import QTimer, QUrl
from PySide6.QtNetwork import (
    QNetworkProxy, QNetworkProxyFactory, QNetworkProxyQuery, QNetworkReply, QNetworkRequest,
)

from . import __version__
from .i18n import tr
from .core.updates import build_policy, github_cdn


_IDLE_SECONDS = 30
_TOTAL_SECONDS = 120
_HEADERS = {"User-Agent": f"ZipMerge/{__version__}", "Accept-Encoding": "identity",
            "Cache-Control": "no-cache"}


class InvalidResponse(str):
    """A rejected response must not trigger a mirror retry."""


def _can_read(consume):
    ready = getattr(consume, "can_read", None)
    return ready is None or ready()


def _status_error(status, asset):
    if status == 404:
        return tr("未找到安装包。") if asset else tr("尚未发布更新清单。")
    if status in (401, 403):
        return tr("更新服务拒绝访问。")
    if status == 429:
        return tr("检查过于频繁，请稍后再试。")
    if 300 <= status < 400:
        return InvalidResponse(tr("更新服务返回了不允许的重定向。"))
    return tr("更新服务返回 HTTP {0}。", status)


def _cos_proxy(manager, url):
    policy = build_policy()
    if not policy or not url.startswith(policy.base + "releases/") or manager.proxyFactory():
        return None
    proxy = manager.proxy()
    if proxy.type() == QNetworkProxy.ProxyType.DefaultProxy:
        proxies = QNetworkProxyFactory.proxyForQuery(QNetworkProxyQuery(QUrl(url)))
        if not proxies:
            return None
        proxy = proxies[0]
    if proxy.type() == QNetworkProxy.ProxyType.HttpProxy:
        return proxy.hostName(), proxy.port()
    return None


class _Tunnel:
    """Keep blocking HTTPS I/O off the Qt thread. Only the caller touches Qt or files."""

    def __init__(self):
        self.pending = queue.Queue(maxsize=64)
        self.stopped = threading.Event()
        self.sock = None

    def stop(self):
        self.stopped.set()
        sock = self.sock
        if sock is not None:
            try:
                # Interrupt recv without changing SSLSocket's TLS state on this thread.
                socket.socket.shutdown(sock, socket.SHUT_RDWR)
            except OSError:
                pass  # The worker already closed the connection.

    def put(self, item):
        while not self.stopped.is_set():
            try:
                self.pending.put(item, timeout=0.1)
                return
            except queue.Full:
                continue

    def run(self, proxy, url, limit):
        try:
            result = self.download(proxy, urlsplit(url), limit)
        except TimeoutError:
            result = "更新请求超时。"
        except (OSError, http.client.HTTPException, ValueError, OverflowError):
            result = "无法连接更新服务，请检查网络。"
        finally:
            self.sock = None
        self.put(result)

    def download(self, proxy, target, limit):
        connection = http.client.HTTPSConnection(*proxy, timeout=_IDLE_SECONDS,
                                                 context=ssl.create_default_context())
        try:
            connection.set_tunnel(target.hostname, 443)
            try:
                connection.connect()
            except OSError:
                headers = connection.get_proxy_response_headers()
                if headers and "Proxy-Authenticate" in headers:
                    # Only Qt handles proxy authentication, before any asset data.
                    return None
                raise
            self.sock = connection.sock
            if self.stopped.is_set():
                return ""
            connection.request("GET", target.path, headers=_HEADERS)
            with connection.getresponse() as response:
                if response.status != 200:
                    return response.status
                length = response.getheader("Content-Length")
                if response.getheader("Transfer-Encoding") is not None and not response.chunked:
                    return "下载内容不完整。"
                if length is not None:
                    if not length.isascii() or not length.isdigit() or len(length) > 20 or int(length) > limit:
                        return "下载大小超出预期"
                    if int(length) != limit or response.chunked:
                        return "下载内容不完整。"
                if response.getheader("Content-Encoding", "identity").lower() != "identity":
                    return "下载内容不完整。"
                received = 0
                while not self.stopped.is_set():
                    block = response.read1(64 * 1024)
                    if not block:
                        break
                    received += len(block)
                    if received > limit:
                        return "下载大小超出预期"
                    self.put(block)
                return "" if received == limit else "下载内容不完整。"
        finally:
            connection.close()


def _proxy_request(manager, proxy, url, limit, consume, done, authenticate):
    tunnel = _Tunnel()
    timer = QTimer(manager)
    timer.destroyed.connect(tunnel.stop)
    deadline = time.monotonic() + _TOTAL_SECONDS

    def finish(error, cancelled=False):
        nonlocal done
        if done is None:
            return
        callback, done = done, None
        timer.stop()
        timer.deleteLater()
        tunnel.stop()
        if error is None:
            authenticate(url)
        else:
            callback(error, cancelled)

    def cancel(*, shutdown=False):
        finish("", True)

    def drain():
        # Bound each event-loop turn even if the producer keeps filling the queue.
        for _ in range(tunnel.pending.maxsize):
            if done is None:
                return
            if time.monotonic() >= deadline:
                finish(tr("更新请求超时。"))
                return
            if not _can_read(consume):
                return
            try:
                item = tunnel.pending.get_nowait()
            except queue.Empty:
                return
            if item is None:
                finish(None)
                return
            if isinstance(item, int):
                finish(_status_error(item, True))
                return
            if isinstance(item, str):
                error = tr(item) if item else ""
                if item == "下载大小超出预期":
                    error = InvalidResponse(error)
                finish(error)
                return
            try:
                consume(item)
            except (ValueError, OSError) as exc:
                finish(str(exc))
                return

    timer.timeout.connect(drain)
    timer.start(10)
    threading.Thread(target=tunnel.run, args=(proxy, url, limit), daemon=True).start()
    return cancel


def get(manager, url, limit, consume, done, *, asset=False):
    def next_request(target):
        nonlocal cancel
        cancel = _request(manager, target, limit, consume, done, asset)

    # Qt 6.10's internal 64 KiB HTTPS buffer can stall behind an HTTP proxy
    # even with an unlimited QNetworkReply buffer. Keep the same CONNECT route.
    proxy = _cos_proxy(manager, url) if asset else None
    if proxy:
        cancel = _proxy_request(manager, proxy, url, limit, consume, done, next_request)
    else:
        # Only GitHub's first asset request can hand off to a validated CDN URL.
        cancel = _request(manager, url, limit, consume, done, asset, next_request if asset else None)
    return lambda **kwargs: cancel(**kwargs)


def _request(manager, url, limit, consume, done, asset, handoff=None):
    request = QNetworkRequest(QUrl(url))
    if request.url().scheme() != "https":
        raise ValueError("HTTPS required")
    for name, value in _HEADERS.items():
        request.setRawHeader(name.encode("ascii"), value.encode("ascii"))
    request.setTransferTimeout(_IDLE_SECONDS * 1000 if asset else 12000)
    request.setAttribute(QNetworkRequest.Attribute.RedirectPolicyAttribute,
                         QNetworkRequest.RedirectPolicy.ManualRedirectPolicy)
    for attribute in (QNetworkRequest.Attribute.CookieLoadControlAttribute,
                      QNetworkRequest.Attribute.CookieSaveControlAttribute,
                      QNetworkRequest.Attribute.AuthenticationReuseAttribute):
        request.setAttribute(attribute, QNetworkRequest.LoadControl.Manual)
    reply = manager.get(request)
    reply.setReadBufferSize(256 * 1024)
    deadline = QTimer(reply)
    deadline.setSingleShot(True)
    resume = QTimer(reply)
    resume.setSingleShot(True)
    received, failure, complete = 0, "", False
    cancel_requested = False
    cdn = None

    def deliver(error, cancelled):
        nonlocal done
        callback, done = done, None
        if callback is not None:
            if cdn and not cancel_requested and not cancelled:
                handoff(cdn)
            else:
                callback("" if cancel_requested else error, cancelled or cancel_requested)

    def cancel(*, shutdown=False):
        nonlocal cancel_requested
        if done is None:
            return
        cancel_requested = True
        if not complete:
            reply.abort()
        if shutdown:
            # A window may be shutting down with no more event-loop turns.
            deliver("", True)

    def fail(reason):
        nonlocal failure
        failure = reason
        # Do not re-enter the Qt network backend from a header or read signal.
        if not complete:
            QTimer.singleShot(0, reply, lambda: None if complete else reply.abort())

    def headers():
        nonlocal cdn
        if failure:
            return
        status = reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute)
        if status is None:
            return
        if status != 200:
            if status == 302 and handoff and not received:
                target = bytes(reply.rawHeader("Location")).decode("ascii", errors="replace")
                if github_cdn(url, target):
                    cdn = target
                    fail("GitHub CDN")
                    return
            fail(_status_error(status, asset))
            return
        length = bytes(reply.rawHeader("Content-Length"))
        if length and (not length.isdigit() or len(length) > 20 or int(length) > limit):
            fail(InvalidResponse(tr("下载大小超出预期")))

    def drain():
        nonlocal received
        if failure or done is None or not reply.isOpen():
            return
        while reply.bytesAvailable():
            if not _can_read(consume):
                resume.start(10)
                return
            block = bytes(reply.read(128 * 1024))
            if not block:
                break
            received += len(block)
            if received > limit:
                fail(InvalidResponse(tr("下载大小超出预期")))
                return
            try:
                consume(block)
            except (ValueError, OSError) as exc:
                fail(str(exc))
                return

    def finish():
        nonlocal complete
        if complete:
            return
        headers()
        drain()
        if not failure and not cancel_requested and reply.isOpen() and reply.bytesAvailable():
            resume.start(10)
            return
        complete = True
        resume.stop()
        deadline.stop()
        error = failure
        cancelled = reply.error() == QNetworkReply.NetworkError.OperationCanceledError and not error
        if not error and not cancelled:
            length = bytes(reply.rawHeader("Content-Length"))
            if (reply.error() != QNetworkReply.NetworkError.NoError
                    or reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute) != 200):
                error = tr("无法连接更新服务，请检查网络。")
            elif not received or (length and int(length) != received):
                error = tr("下载内容不完整。")
        # A retry must wait for the old native reply to be destroyed, including
        # when the previous download was cancelled before the first byte.
        def disposed():
            if done is not None:
                QTimer.singleShot(0, manager, lambda: deliver(error, cancelled))
        reply.setParent(None)
        reply.destroyed.connect(disposed)
        reply.deleteLater()

    resume.timeout.connect(lambda: finish() if reply.isFinished() else drain())
    deadline.timeout.connect(lambda: fail(tr("更新请求超时。")))
    deadline.start(_TOTAL_SECONDS * 1000 if asset else 20000)
    reply.metaDataChanged.connect(headers)
    reply.readyRead.connect(drain)
    reply.finished.connect(finish)
    return cancel
