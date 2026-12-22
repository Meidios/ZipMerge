"""临时目录管理：按会话分子目录，关闭时清理，启动时扫除残留。"""

from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path

from .paths import long_path

STALE_MARKER = "session-"


def default_root() -> Path:
    """默认临时根目录：%TEMP%\\ZipMerge。"""
    return Path(tempfile.gettempdir()) / "ZipMerge"


def session_root(root: Path) -> Path:
    return root.absolute() / "ZipMerge-Sessions"


def _linked(path: Path) -> bool:
    return path.is_symlink() or os.path.isjunction(path)


def create_session_dir(root: Path, token: str = "") -> Path:
    folder = session_root(root)
    folder.mkdir(parents=True, exist_ok=True)
    if _linked(folder):
        raise OSError(f"Linked session directory: {folder}")
    path = Path(tempfile.mkdtemp(prefix=f"{STALE_MARKER}{token or 'session'}-", dir=str(folder)))
    (path / ".zipmerge-session").write_text(path.name, encoding="utf-8")
    return path


def owned_sessions(root: Path, keep: set[Path] | None = None) -> list[Path]:
    folder = session_root(root)
    if not folder.is_dir() or _linked(folder):
        return []
    active = {path.resolve() for path in keep or ()}
    result = []
    for path in folder.iterdir():
        marker = path / ".zipmerge-session"
        if (not path.name.startswith(STALE_MARKER) or _linked(path) or not path.is_dir()
                or path.resolve() in active or _linked(marker) or not marker.is_file()):
            continue
        if marker.stat().st_size <= 1024 and marker.read_bytes() == path.name.encode("utf-8"):
            result.append(path)
    return result


def session_usage(paths: list[Path]) -> tuple[int, int]:
    count = size = 0
    for path in paths:
        for base, dirs, files in os.walk(path):
            dirs[:] = [name for name in dirs if not _linked(Path(base) / name)]
            for name in files:
                item = Path(base) / name
                if item != path / ".zipmerge-session":
                    count += 1
                    size += item.lstat().st_size
    return count, size


def clear_sessions(root: Path, paths: list[Path], keep: set[Path] | None = None) -> int:
    eligible = set(owned_sessions(root, keep))
    removed = 0
    for path in paths:
        if path in eligible and not _linked(path):
            try:
                shutil.rmtree(long_path(path))
                removed += 1
            except OSError:
                continue
    return removed


def remove_dir(path: Path) -> None:
    if path.exists():
        shutil.rmtree(long_path(path), ignore_errors=True)


def purge_stale(root: Path, keep: set[Path] | None = None) -> int:
    try:
        return clear_sessions(root, owned_sessions(root, keep), keep)
    except OSError:
        return 0
