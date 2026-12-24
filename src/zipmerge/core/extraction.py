"""解压选择归一化、输出规划与落地前冲突检查。"""

from __future__ import annotations

import os
from dataclasses import dataclass
from itertools import chain
from pathlib import Path
from threading import Event
from typing import Iterable, Literal

from zipmerge.i18n import tr
from ..engine import ArchiveCancelled, ArchiveEntry, ArchiveListing
from ..util.paths import normalize_entry_path, safe_relative_path
from .imports import archive_display_name
from .session import SourceArchive

OverwriteMode = Literal["overwrite", "skip"]


@dataclass(frozen=True)
class ExtractionSelection:
    """源包树中的一个选择；空条目路径表示整个压缩包。"""

    source_id: str
    entry_path: str = ""


@dataclass(frozen=True)
class ExtractionJob:
    """对一个源压缩包执行的一次 7-Zip 解压。"""

    source_id: str
    archive_path: Path
    archive_name: str
    paths: tuple[str, ...] | None
    output_dir: Path
    password: str | None
    file_targets: tuple[Path, ...]
    dir_targets: tuple[Path, ...]
    total_size: int = 0
    packed_size: int = 0


@dataclass(frozen=True)
class ExtractionPlan:
    destination: Path
    jobs: tuple[ExtractionJob, ...]

    @property
    def file_count(self) -> int:
        return sum(len(job.file_targets) for job in self.jobs)

    @property
    def dir_count(self) -> int:
        keys = {str(path).casefold() for job in self.jobs for path in job.dir_targets}
        return len(keys)


@dataclass(frozen=True)
class ExtractionConflicts:
    """解压前可处理的已有文件，以及必须中止的结构冲突。"""

    existing_files: tuple[Path, ...] = ()
    structural: tuple[str, ...] = ()
    internal: tuple[str, ...] = ()

    @property
    def blocking(self) -> bool:
        return bool(self.structural or self.internal)


def _canonical_paths(paths: Iterable[str]) -> tuple[str, ...] | None:
    normalized: list[str] = []
    seen: set[str] = set()
    for raw in paths:
        path = normalize_entry_path(raw)
        key = path.casefold()
        if key in seen:
            continue
        seen.add(key)
        normalized.append(path)
    if any(not path for path in normalized):
        return None

    result: list[str] = []
    for path in normalized:
        key = path.casefold()
        if any(key.startswith(parent.casefold() + "\\") for parent in normalized if parent != path):
            continue
        result.append(path)
    return tuple(result)


def _selected_entries(source: SourceArchive, paths: tuple[str, ...] | None):
    if paths is None:
        return source.listing.entries
    prefixes = tuple(path.casefold() for path in paths)
    return [
        entry
        for entry in source.listing.entries
        if any(
            entry.path.casefold() == prefix
            or entry.path.casefold().startswith(prefix + "\\")
            for prefix in prefixes
        )
    ]


def _unique_folder_name(name: str, used: set[str]) -> str:
    base = name or tr("压缩包")
    candidate = base
    index = 2
    while candidate.casefold() in used:
        candidate = f"{base}_{index}"
        index += 1
    used.add(candidate.casefold())
    return candidate


def build_extraction_plan(
    sources: dict[str, SourceArchive],
    selections: Iterable[ExtractionSelection],
    destination: str | Path,
    *,
    wrap_whole_archives: bool = True,
) -> ExtractionPlan:
    """把源包树选择转换为稳定、可预检的逐源解压任务。"""
    grouped: dict[str, list[str]] = {}
    for selection in selections:
        if selection.source_id not in sources:
            continue
        grouped.setdefault(selection.source_id, []).append(selection.entry_path)
    if not grouped:
        raise ValueError(tr("没有可解压的源包或条目"))

    root = Path(destination).resolve()
    multiple_sources = len(grouped) > 1
    used_folders: set[str] = set()
    jobs: list[ExtractionJob] = []
    for source_id, raw_paths in grouped.items():
        source = sources[source_id]
        paths = _canonical_paths(raw_paths)
        wrapped = multiple_sources or (paths is None and wrap_whole_archives)
        output_dir = root
        if wrapped:
            output_dir /= _unique_folder_name(source.display_name, used_folders)

        jobs.append(
            _build_job(
                source_id, source.archive_path, paths, output_dir, source.password,
                _selected_entries(source, paths), wrapped,
                packed_size=source.listing.physical_size if paths is None else 0,
            )
        )
    return ExtractionPlan(root, tuple(jobs))


def build_extract_here_plan(
    archive: Path,
    listing: ArchiveListing,
    password: str | None,
    wrap_flat: bool,
    *,
    cancel: Event | None = None,
) -> ExtractionPlan:
    """Plan direct extraction from the listing without mounting a session tree."""
    name = archive_display_name(archive)
    wrapped = wrap_flat and listing.only_root_files
    root = archive.parent
    output_dir = root / name if wrapped else root
    job = _build_job(name, archive, None, output_dir, password, listing.entries, wrapped,
                     packed_size=listing.physical_size, cancel=cancel)
    return ExtractionPlan(root, (job,))


def build_shell_extraction_plan(
    archives: list[tuple[Path, ArchiveListing, str | None]],
    destination: Path | None,
    separate: bool,
    *,
    cancel: Event | None = None,
) -> ExtractionPlan:
    """Plan complete archives in Shell order. A missing destination means beside each archive."""
    root = (destination or archives[0][0].parent).resolve()
    jobs = []
    names: dict[Path, set[str]] = {}
    for archive, listing, password in archives:
        output = root if destination is not None else archive.parent
        if separate:
            output /= _unique_folder_name(archive_display_name(archive), names.setdefault(output, set()))
        jobs.append(_build_job(
            str(archive), archive, None, output, password, listing.entries, separate,
            packed_size=listing.physical_size, cancel=cancel,
        ))
    return ExtractionPlan(root, tuple(jobs))


def _check_cancel(cancel: Event | None) -> None:
    if cancel is not None and cancel.is_set():
        raise ArchiveCancelled(tr("操作已取消"))


def _build_job(
    source_id: str,
    archive: Path,
    paths: tuple[str, ...] | None,
    output_dir: Path,
    password: str | None,
    entries: Iterable[ArchiveEntry],
    wrapped: bool,
    *,
    packed_size: int,
    cancel: Event | None = None,
) -> ExtractionJob:
    files: list[Path] = []
    dirs = {output_dir} if wrapped else set()
    # Track already visited ancestors separately from explicit directory entries.
    parents = {output_dir}
    total_size = 0
    for entry in entries:
        _check_cancel(cancel)
        target = output_dir / safe_relative_path(entry.path)
        if entry.is_dir:
            dirs.add(target)
        else:
            files.append(target)
            total_size += entry.size
        parent = target.parent
        while parent not in parents and parent.is_relative_to(output_dir):
            dirs.add(parent)
            parents.add(parent)
            parent = parent.parent
    return ExtractionJob(
        source_id, archive, archive.name, paths, output_dir, password, tuple(files),
        tuple(sorted(dirs, key=lambda value: str(value).casefold())), total_size, packed_size,
    )


def inspect_extraction_conflicts(
    plan: ExtractionPlan, *, cancel: Event | None = None,
) -> ExtractionConflicts:
    """按 Windows 大小写不敏感语义检查计划内部与磁盘现状。"""
    expected: dict[str, tuple[Path, bool, int]] = {}
    internal: list[str] = []
    existing: list[Path] = []
    sources = {job.archive_path.resolve() for job in plan.jobs}
    for index, job in enumerate(plan.jobs):
        targets = chain(
            ((path, True) for path in job.dir_targets),
            ((path, False) for path in job.file_targets),
        )
        for path, is_dir in targets:
            _check_cancel(cancel)
            key = str(path).casefold()
            previous = expected.get(key)
            if previous is not None:
                if previous[1] != is_dir or (not is_dir and previous[2] == index):
                    internal.append(str(path))
                elif not is_dir:
                    # The preceding archive will create this file before this job runs.
                    existing.append(path)
            expected[key] = (path, is_dir, index)

    structural: list[str] = []
    root_exists = plan.destination.exists()
    root_is_dir = root_exists and plan.destination.is_dir()
    if root_exists and not root_is_dir:
        structural.append(tr("目标路径不是文件夹：{0}", plan.destination))
    elif root_is_dir and not os.access(plan.destination, os.W_OK):
        structural.append(tr("目标文件夹不可写：{0}", plan.destination))

    # Cache each directory's state. If a directory is missing, none of its children
    # can conflict on disk. Report a blocking parent only once per directory.
    directories = {plan.destination: root_is_dir}

    def check_directory(path: Path) -> bool:
        if path.is_dir():
            return True
        if path.exists():
            structural.append(tr("需要文件夹，但已有文件：{0}", path))
        return False

    def directory_exists(path: Path) -> bool:
        pending: list[Path] = []
        while path not in directories and path.is_relative_to(plan.destination):
            pending.append(path)
            path = path.parent
        if path not in directories:
            directories[path] = check_directory(path)
        exists = directories[path]
        for child in reversed(pending):
            exists = exists and check_directory(child)
            directories[child] = exists
        return exists

    for path, is_dir, _ in expected.values():
        _check_cancel(cancel)
        if is_dir:
            directory_exists(path)
        elif directory_exists(path.parent) and path.exists():
            if path.resolve() in sources or any(src.exists() and path.samefile(src) for src in sources):
                structural.append(tr("目标文件是所选的源压缩包：{0}", path))
            elif path.is_dir():
                structural.append(tr("需要文件，但已有文件夹：{0}", path))
            else:
                existing.append(path)

    return ExtractionConflicts(
        existing_files=tuple(sorted(existing, key=lambda value: str(value).casefold())),
        structural=tuple(dict.fromkeys(structural)),
        internal=tuple(dict.fromkeys(internal)),
    )
