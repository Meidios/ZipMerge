"""把虚拟目标树物化为普通目录，供资源管理器拖出与导出暂存复用。"""

from __future__ import annotations

import shutil
from uuid import uuid4
import threading
from dataclasses import dataclass
from pathlib import Path

from zipmerge.i18n import tr
from ..engine import ArchiveCancelled, ArchiveError, extract_entries
from ..util.paths import long_path
from .conflict import detect_conflicts
from .exporter import ExportCancelled, ExportFailure, ProgressFn, _Reporter, place_files
from .nodes import NodeKind, TargetNode
from .plan import Mapping
from .space import check_layout_space
from .preflight import prepare_inputs
from .session import SourceArchive


@dataclass(frozen=True)
class MaterializeRequest:
    """一次目录物化请求；``destination`` 必须是本次操作的独立目录。"""

    root: TargetNode
    sources: dict[str, SourceArchive]
    destination: Path


@dataclass(frozen=True)
class MaterializeResult:
    destination: Path
    paths: tuple[Path, ...]
    file_count: int
    dir_count: int


def top_level_nodes(nodes: list[TargetNode]) -> list[TargetNode]:
    """去重并移除已被另一选中目录覆盖的后代节点。"""
    unique: list[TargetNode] = []
    seen: set[int] = set()
    for node in nodes:
        if node.uid not in seen:
            seen.add(node.uid)
            unique.append(node)
    selected = set(unique)
    return [
        node for node in unique
        if not any(parent in selected for parent in _parents(node))
    ]


def build_target_drag_root(nodes: list[TargetNode]) -> TargetNode:
    root = TargetNode(name="", is_dir=True, kind=NodeKind.VIRTUAL_DIR)
    for node in top_level_nodes(nodes):
        root.add(node.clone())
    return root


def build_source_drag_root(
    nodes: list[TargetNode], sources: dict[str, SourceArchive]
) -> TargetNode:
    """按整包/单包部分/跨包规则构建源树拖出结构。"""
    chosen = top_level_nodes(nodes)
    root = TargetNode(name="", is_dir=True, kind=NodeKind.VIRTUAL_DIR)
    grouped: dict[str, list[TargetNode]] = {}
    for node in chosen:
        ref = node.source
        if ref is not None and ref.source_id:
            grouped.setdefault(ref.source_id, []).append(node)
    if len(grouped) <= 1:
        for node in chosen:
            root.add(node.clone())
        return root

    used: set[str] = set()
    for source_id, selected in grouped.items():
        source = sources.get(source_id)
        base = source.display_name if source is not None else source_id
        name = _unique_top_name(base, used)
        wrapper = TargetNode(name=name, is_dir=True, kind=NodeKind.VIRTUAL_DIR)
        # 整包根已自带同名包装，跨源时只取它的内容，避免双层包名。
        if any(node.parent is None for node in selected):
            whole = next(node for node in selected if node.parent is None)
            for child in whole.children:
                wrapper.add(child.clone())
        else:
            for node in selected:
                wrapper.add(node.clone())
        root.add(wrapper)
    return root


def _parents(node: TargetNode):
    current = node.parent
    while current is not None:
        yield current
        current = current.parent


def _unique_top_name(base: str, used: set[str]) -> str:
    candidate = base
    index = 2
    while candidate.casefold() in used:
        candidate = f"{base}_{index}"
        index += 1
    used.add(candidate.casefold())
    return candidate


def materialize_directory(
    request: MaterializeRequest,
    on_progress: ProgressFn | None = None,
    cancel: threading.Event | None = None,
) -> MaterializeResult:
    """将请求树写到目录；失败或取消时移除本次候选目录。"""
    reporter = _Reporter(on_progress, cancel)
    destination = Path(request.destination)
    raw_root = destination / f".zipmerge-raw-{uuid4().hex}"
    reporter.check_cancelled()
    try:
        prepared = prepare_inputs(request.root, request.sources, cancel)
        mappings = prepared.mappings
        check_layout_space(prepared, mappings, destination, warn=lambda msg: reporter.report(0, msg))
    except ArchiveCancelled as exc:
        raise ExportCancelled() from exc
    except OSError as exc:
        raise ExportFailure(str(exc)) from exc
    if not mappings:
        raise ExportFailure(tr("没有可拖出的内容"))
    folded: dict[str, Mapping] = {}
    path_collisions: list[str] = []
    for item in mappings:
        key = item.target_path.casefold()
        previous = folded.get(key)
        if previous is not None:
            path_collisions.append(item.target_path)
        else:
            folded[key] = item
    conflicts = detect_conflicts(mappings)
    if conflicts or path_collisions:
        unsafe_paths = path_collisions + [item.target_path for item in conflicts]
        unsafe_paths = list(dict.fromkeys(unsafe_paths))
        paths = "\n".join(f"• {path}" for path in unsafe_paths[:12])
        more = tr("\n另有 {0} 项", len(unsafe_paths) - 12) if len(unsafe_paths) > 12 else ""
        raise ExportFailure(tr("所选内容存在不安全的同名或文件/目录冲突：\n{0}{1}", paths, more))

    if destination.is_dir() and any(destination.iterdir()):
        raise ExportFailure(tr("暂存目录非空：{0}", destination))
    try:
        destination.mkdir(parents=True, exist_ok=True)
        for item in mappings:
            if item.is_dir:
                (destination / item.target_path).mkdir(parents=True, exist_ok=True)

        archive_items = [
            item for item in mappings
            if not item.is_dir and item.kind is NodeKind.ARCHIVE_ENTRY
        ]
        by_source: dict[str, list[Mapping]] = {}
        for item in archive_items:
            ref = item.node.source
            if ref is not None and ref.source_id:
                by_source.setdefault(ref.source_id, []).append(item)

        source_count = max(1, len(by_source))
        for position, (source_id, items) in enumerate(sorted(by_source.items())):
            reporter.check_cancelled()
            source = request.sources.get(source_id)
            if source is None:
                raise ExportFailure(tr("找不到源压缩包记录：{0}", source_id))
            start = int(60 * position / source_count)
            end = int(60 * (position + 1) / source_count)
            emit = reporter.segment(start, end)
            output = raw_root / source_id
            try:
                extract_entries(
                    source.archive_path,
                    list(dict.fromkeys(item.node.source.entry_path for item in items)),
                    output,
                    password=source.password,
                    on_progress=lambda pct, _text, e=emit, name=source.archive_path.name: e(
                        pct, tr("正在准备 {0}…", name)
                    ),
                    cancel=cancel,
                )
            except ArchiveCancelled as exc:
                raise ExportCancelled() from exc
            except ArchiveError as exc:
                raise ExportFailure(
                    tr("提取 {0} 失败：{1}", source.archive_path.name, exc.message), detail=exc.output
                ) from exc

        layout_items = [
            item for item in mappings
            if item.kind in {NodeKind.ARCHIVE_ENTRY, NodeKind.DISK_FILE}
            and not item.is_dir
        ]
        place_files(layout_items, raw_root, destination, reporter, reporter.segment(60, 99))

        prepared.check(cancel)
        shutil.rmtree(long_path(raw_root), ignore_errors=True)
        reporter.report(100, tr("拖出内容已准备完成"))
        paths = tuple(destination / child.name for child in request.root.children)
        return MaterializeResult(
            destination=destination,
            paths=paths,
            file_count=sum(not item.is_dir for item in mappings),
            dir_count=sum(item.is_dir for item in mappings),
        )
    except ArchiveCancelled as exc:
        shutil.rmtree(long_path(destination), ignore_errors=True)
        raise ExportCancelled() from exc
    except (ExportCancelled, ExportFailure):
        shutil.rmtree(long_path(destination), ignore_errors=True)
        raise
    except OSError as exc:
        shutil.rmtree(long_path(destination), ignore_errors=True)
        raise ExportFailure(tr("无法准备拖出内容：{0}", exc)) from exc
