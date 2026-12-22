"""Bounded HTTPS transport shared by the desktop client and headless probe."""

from PySide6.QtCore import QTimer, QUrl
from PySide6.QtNetwork import QNetworkReply, QNetworkRequest

from . import __version__
from .i18n import tr
from .core.updates import github_cdn


def get(manager, url, limit, consume, done, *, asset=False):
    # Manual redirects everywhere. Treat GitHub's temporary asset URL as a
    # separate, tightly constrained request. Never persist or log the URL.
    def next_request(target):
        nonlocal cancel
        cancel = _request(manager, target, limit, consume, done, asset)
    cancel = _request(manager, url, limit, consume, done, asset, next_request if asset else None)
    return lambda **kwargs: cancel(**kwargs)


def _request(manager, url, limit, consume, done, asset, handoff=None):
    request = QNetworkRequest(QUrl(url))
    if request.url().scheme() != "https":
        raise ValueError("HTTPS required")
    request.setRawHeader(b"User-Agent", f"ZipMerge/{__version__}".encode("ascii"))
    request.setRawHeader(b"Accept-Encoding", b"identity")
    request.setRawHeader(b"Cache-Control", b"no-cache")
    request.setTransferTimeout(30000 if asset else 12000)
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
            if status == 404:
                fail(tr("未找到安装包。") if asset else tr("尚未发布更新清单。"))
            elif status in (401, 403):
                fail(tr("更新服务拒绝访问。"))
            elif status == 429:
                fail(tr("检查过于频繁，请稍后再试。"))
            elif 300 <= status < 400:
                fail(tr("更新服务返回了不允许的重定向。"))
            else:
                fail(tr("更新服务返回 HTTP {0}。", status))
            return
        length = bytes(reply.rawHeader("Content-Length"))
        if length and (not length.isdigit() or len(length) > 20 or int(length) > limit):
            fail(tr("下载大小超出预期"))

    def drain():
        nonlocal received
        if failure or done is None or not reply.isOpen():
            return
        while reply.bytesAvailable():
            block = bytes(reply.read(128 * 1024))
            if not block:
                break
            received += len(block)
            if received > limit:
                fail(tr("下载大小超出预期"))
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
        complete = True
        deadline.stop()
        headers()
        drain()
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

    deadline.timeout.connect(lambda: fail(tr("更新请求超时。")))
    deadline.start(120000 if asset else 20000)
    reply.metaDataChanged.connect(headers)
    reply.readyRead.connect(drain)
    reply.finished.connect(finish)
    return cancel
