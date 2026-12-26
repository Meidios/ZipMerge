"""Bounded, cancellable installer writes. Only the worker touches the filesystem."""

import hashlib
import os
import queue
import tempfile
import threading
from contextlib import contextmanager
from pathlib import Path

from PySide6.QtCore import QObject, Signal

from ..core.updates import InstallerDigest
from ..i18n import tr
from ..platform.installer import open_installer


@contextmanager
def temporary(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    out = tempfile.NamedTemporaryFile(dir=path.parent, suffix=".part", delete=False)
    part = Path(out.name)
    try:
        with out:
            yield out
    finally:
        part.unlink(missing_ok=True)


def commit(out, path):
    out.flush()
    os.fsync(out.fileno())
    out.close()
    part = Path(out.name)
    if os.name == "nt":
        Path(str(part) + ":Zone.Identifier").write_bytes(b"[ZoneTransfer]\r\nZoneId=3\r\n")
    os.replace(part, path)


def copy_verified(source, dest, asset, cancelled):
    """Never modify, promote by rename, or execute the user's original."""
    if not source or source == dest:
        return False
    try:
        stream = open_installer(source)
    except OSError:
        return False
    with stream:
        if (os.fstat(stream.fileno()).st_size != asset.size or
                hashlib.file_digest(stream, "sha256").hexdigest() != asset.sha256):
            return False
        stream.seek(0)
        with temporary(dest) as out:
            digest = InstallerDigest(asset)
            while block := stream.read(128 * 1024):
                if cancelled.is_set():
                    return False
                digest.update(block)
                out.write(block)
            if cancelled.is_set() or not digest.valid():
                return False
            commit(out, dest)
            return True


class Transfer(QObject):
    finished = Signal(str)

    def __init__(self, path, asset):
        super().__init__()
        self.path = path
        self.asset = asset
        self.blocks = queue.Queue(maxsize=32)
        self.cancelled = threading.Event()
        self.complete = threading.Event()
        self.error = ""
        self.received = 0

    def can_read(self):
        return not self.blocks.full() or self.cancelled.is_set()

    def finish(self, error, cancelled):
        self.error = error
        if cancelled or error:
            self.cancelled.set()
        self.complete.set()

    def run(self):
        error = ""
        try:
            self._write()
        except (OSError, ValueError) as exc:
            error = tr("无法保存安装包：{0}", exc)
            self.cancelled.set()
        self.finished.emit(error)

    def _write(self):
        digest = InstallerDigest(self.asset)
        with temporary(self.path) as out:
            while not self.cancelled.is_set():
                if self.complete.is_set() and self.blocks.empty():
                    break
                try:
                    block = self.blocks.get(timeout=0.03)
                except queue.Empty:
                    continue
                digest.update(block)
                if out.write(block) != len(block):
                    raise OSError(tr("无法写入安装包。"))
            if self.cancelled.is_set():
                return
            if not digest.valid():
                raise ValueError(tr("安装包不完整或 SHA-256 校验不一致，未启动安装。"))
            commit(out, self.path)
