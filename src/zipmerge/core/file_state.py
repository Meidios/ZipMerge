"""File identity checks shared by export preparation and commit."""

import os
import threading
from collections.abc import Iterable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from zipmerge.i18n import tr
from ..engine import ArchiveCancelled


class SourceChanged(OSError):
    def __init__(self, path):
        self.path = Path(path)
        super().__init__(tr("来源已变化，请重新读取：{0}", path))


def check_cancel(cancel):
    if cancel is not None and cancel.is_set():
        raise ArchiveCancelled(tr("操作已取消"))


@dataclass(frozen=True)
class FileState:
    device: int
    inode: int
    size: int
    modified: int

    @classmethod
    def read(cls, path: Path):
        info = path.stat()
        return cls(info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)


@dataclass(frozen=True)
class DiskSnapshot:
    directories: dict[str, FileState]
    files: dict[str, FileState]


def scan_disk(path: Path, directory: bool, cancel=None) -> DiskSnapshot:
    check_cancel(cancel)
    if not directory:
        return DiskSnapshot({}, {"": FileState.read(path)})

    def fail(error):
        raise error

    directories = {}
    files = {}
    for folder, children, names in path.walk(on_error=fail):
        check_cancel(cancel)
        children[:] = sorted((name for name in children if not (folder / name).is_junction()),
                             key=str.casefold)
        directories[str(folder.relative_to(path))] = FileState.read(folder)
        for name in sorted(names, key=str.casefold):
            check_cancel(cancel)
            child = folder / name
            if not child.is_symlink():
                files[str(child.relative_to(path))] = FileState.read(child)
    return DiskSnapshot(directories, files)


_scans = ThreadPoolExecutor(max_workers=2, thread_name_prefix="ZipMerge-scan")
_pending = set()
_lock = threading.Lock()


def _finished(future):
    with _lock:
        _pending.discard(future)


def scans_stopped():
    with _lock:
        return not _pending


def start_scan(path: Path, directory: bool, cancel=None) -> Future:
    if directory:
        future = _scans.submit(scan_disk, path, True, cancel)
        with _lock:
            _pending.add(future)
        future.add_done_callback(_finished)
        return future
    result = Future()
    result.set_result(scan_disk(path, False, cancel))
    return result


def await_scan(future, cancel=None):
    while not future.done():
        check_cancel(cancel)
        try:
            return future.result(timeout=0.1)
        except TimeoutError:
            continue
    return future.result()


def check_disk(ref, cancel=None):
    path = Path(ref.disk_path)
    try:
        expected = await_scan(ref.baseline, cancel) if ref.baseline is not None else None
    except OSError as exc:
        raise SourceChanged(path) from exc
    actual = scan_disk(path, ref.kind.value == "disk_dir", cancel)
    if expected is not None and actual != expected:
        for name in actual.files.keys() | expected.files.keys():
            if actual.files.get(name) != expected.files.get(name):
                raise SourceChanged(path / name)
        raise SourceChanged(path)
    return actual


@dataclass(frozen=True)
class OutputState:
    path: Path
    file: FileState | None

    @classmethod
    def read(cls, path: Path):
        if path.is_symlink() or path.is_junction():
            raise OSError(tr("请选择非链接的输出文件：{0}", path))
        resolved = path.resolve()
        try:
            state = FileState.read(path)
        except FileNotFoundError:
            state = None
        return cls(resolved, state)

    def protected_by(self, inputs: Iterable[Path], cancel=None) -> Path | None:
        for source in inputs:
            check_cancel(cancel)
            if source == self.path:
                return source
            if self.file is None:
                continue
            try:
                info = source.stat()
            except FileNotFoundError:
                continue
            if self.file.inode and (info.st_dev, info.st_ino) == (self.file.device, self.file.inode):
                return source
            if not self.file.inode or not info.st_ino:
                raise OSError(tr("无法确认文件身份，请另存为：{0}", self.path))
        return None

    def commit(self, candidate: Path, destination: Path):
        if self != OutputState.read(destination):
            raise OSError(tr("目标文件已变化，请重新确认：{0}", destination))
        if self.file is not None:
            os.replace(candidate, destination)
        elif os.name == "nt":
            candidate.rename(destination)
        else:
            os.link(candidate, destination)
