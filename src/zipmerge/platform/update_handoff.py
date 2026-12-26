"""Prepare a verified, independently runnable copy outside of the installation."""

import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from .. import __version__
from ..i18n import tr
from .installer import open_installer
from .update_helper import CANCEL, COMMIT, READY, check_host, fresh_env


class Ticket:
    def __init__(self, process):
        self.process = process

    def alive(self):
        return self.process.poll() is None and not self.process.stdin.closed

    def finish(self, commit):
        stream = self.process.stdin
        if stream.closed:
            return False
        try:
            with stream:
                stream.write(COMMIT if commit else CANCEL)
                stream.flush()
            return True
        except OSError:
            return False
        finally:
            self.process.stdout.close()


def _stage(folder, name, write):
    with tempfile.NamedTemporaryFile(dir=folder, delete=False, suffix=".part") as out:
        part = Path(out.name)
        try:
            write(out)
            out.flush()
            os.fsync(out.fileno())
            out.close()
            target = folder / name
            os.replace(part, target)
            return target
        finally:
            out.close()
            part.unlink(missing_ok=True)


def prepare(path, release, cancelled):
    if not getattr(sys, "frozen", False) or os.name != "nt":
        raise OSError(tr("一键更新仅适用于已安装的 Windows 版本。"))
    host = Path(sys.executable)
    check_host(host, __version__)
    folder = path.parent
    if path.resolve(strict=True) != path or path.name != f"ZipMerge-Setup-{release.version}.exe":
        raise ValueError("Invalid update cache")
    original = Path(sys._MEIPASS) / "ZipMergeUpdater.exe"
    _stage(folder, path.with_suffix(".json").name, lambda out: out.write(release.raw))
    with open_installer(original) as source:
        helper = _stage(folder, f"ZipMergeUpdater-{release.version}.exe",
                        lambda out: shutil.copyfileobj(source, out))
        source.seek(0)
        with open_installer(helper) as copy:
            if hashlib.file_digest(source, "sha256").digest() != hashlib.file_digest(copy, "sha256").digest():
                raise OSError("Helper copy mismatch")
            process = subprocess.Popen(
                [str(helper), str(os.getpid()), release.version, hashlib.sha256(release.raw).hexdigest()],
                cwd=folder, env=fresh_env(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW, bufsize=0)
    ticket = Ticket(process)
    try:
        os.set_blocking(process.stdout.fileno(), False)
        deadline = time.monotonic() + 30
        response = b""
        while not cancelled.wait(0.03) and ticket.alive() and time.monotonic() < deadline:
            try:
                response += process.stdout.read(32) or b""
            except BlockingIOError:
                continue
            if response == READY:
                return ticket
            if len(response) >= len(READY):
                break
        raise OSError(tr("更新助手未就绪，请检查安装位置和安装包。"))
    except BaseException:
        ticket.finish(False)
        raise
