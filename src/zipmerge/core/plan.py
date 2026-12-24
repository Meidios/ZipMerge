"""导出计划：把目标树展开为「来源 → 目标相对路径」的映射列表。"""

from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path

from .file_state import check_cancel, check_disk
from .nodes import NodeKind, SourceRef, TargetNode


@dataclass(frozen=True)
class Mapping:
    """一条导出映射。目录映射用于保证空目录被创建。"""

    node: TargetNode
    target_path: str
    is_dir: bool

    @property
    def kind(self) -> NodeKind:
        return self.node.kind

    @property
    def source_id(self) -> str | None:
        return self.node.source.source_id if self.node.source else None

    def with_path(self, target_path: str) -> Mapping:
        return replace(self, target_path=target_path)


def _disk_directory_mappings(node: TargetNode, target_path: str, snapshot) -> list[Mapping]:
    source = Path(node.source.disk_path)
    result = []
    for name in snapshot.directories:
        directory = TargetNode(name=(source / name).name, is_dir=True)
        result.append(Mapping(directory, str(Path(target_path) / name), True))
    for name, state in snapshot.files.items():
        ref = SourceRef(kind=NodeKind.DISK_FILE, disk_path=str(source / name), archive_size=state.size)
        file = TargetNode(name=Path(name).name, is_dir=False, kind=NodeKind.DISK_FILE, source=ref)
        result.append(Mapping(file, str(Path(target_path) / name), False))
    return result


def build_export_plan(root: TargetNode, *, expand_disk_dirs: bool = False, cancel=None,
                      snapshots=None) -> list[Mapping]:
    """Expand disk references using the exact snapshot checked for this operation."""
    if snapshots is None:
        snapshots = {}
    mappings: list[Mapping] = []

    def visit(node: TargetNode) -> None:
        for child in node.children:
            check_cancel(cancel)
            target_path = child.path()
            ref = child.source
            if expand_disk_dirs and ref and ref.disk_path:
                if ref not in snapshots:
                    snapshots[ref] = check_disk(ref, cancel)
                if child.kind is NodeKind.DISK_DIR:
                    mappings.extend(_disk_directory_mappings(child, target_path, snapshots[ref]))
                else:
                    mappings.append(Mapping(child, target_path, False))
            else:
                mappings.append(Mapping(node=child, target_path=target_path, is_dir=child.is_dir))
            if child.children:
                visit(child)

    visit(root)
    return mappings


def plan_file_count(mappings: list[Mapping]) -> int:
    return sum(1 for item in mappings if not item.is_dir)
