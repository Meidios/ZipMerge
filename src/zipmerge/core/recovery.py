"""Versioned, local, reference-only recovery records for interrupted sessions."""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from dataclasses import astuple
from pathlib import Path

from zipmerge.i18n import tr
from .file_state import await_scan, check_cancel, start_scan
from .nodes import NodeKind, SourceRef, TargetNode, new_root, validate_name
from .session import MergeSession, SourceArchive


def disk_signature(snapshot, cancel=None):
    digest = hashlib.sha256()
    for group in (snapshot.directories, snapshot.files):
        for name, state in sorted(group.items()):
            check_cancel(cancel)
            digest.update(repr((name, astuple(state))).encode("utf-8"))
    return digest.hexdigest()


def capture(session: MergeSession, draft: dict, encrypted: bool):
    """Detach tree state on the UI thread. Resolve immutable scan futures in the writer."""
    sources = {key: {"path": str(src.archive_path), "locked": bool(src.password),
                     "state": list(astuple(src.baseline)) if src.baseline else None}
               for key, src in session.sources.items()}
    rows = []
    indexes = {session.root: -1}
    disk = {}
    for node in session.root.walk(False):
        ref = node.source
        indexes[node] = len(rows)
        key = None
        entry = None
        if ref:
            key = ref.source_id or ref.disk_path
            entry = ref.entry_path
            if ref.disk_path:
                disk[key] = ref.baseline
        rows.append([indexes[node.parent], node.name, node.is_dir, node.kind.value, key, entry])
    return dict(version=1, name=session.name, sources=sources, nodes=rows, disk=disk,
                draft=draft, encrypted=encrypted)


def encode(record):
    # A slow or failed import scan must not block other tabs or window shutdown.
    # An unknown baseline always requires confirmation during recovery.
    disk = {}
    for key, future in record["disk"].items():
        ready = future and future.done() and not future.cancelled() and not future.exception()
        disk[key] = disk_signature(future.result()) if ready else None
    return json.dumps(dict(record, disk=disk), ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def decode(data):
    record = json.loads(data)
    if not isinstance(record, dict) or record.get("version") != 1:
        raise ValueError(tr("无法识别恢复记录的版本。"))
    if (not isinstance(record["name"], str) or not isinstance(record["sources"], dict)
            or not isinstance(record["disk"], dict) or not isinstance(record["draft"], dict)
            or type(record["encrypted"]) is not bool or not isinstance(record["nodes"], list)):
        raise ValueError(tr("恢复记录已损坏。"))
    draft = record["draft"]
    level = draft.get("export/level", 5)
    if (type(level) is not int or not 0 <= level <= 9
            or draft.get("export/format", "zip") not in ("zip", "7z")
            or any(type(value) not in (str, int, bool, type(None)) for value in draft.values())):
        raise ValueError(tr("恢复记录已损坏。"))
    if len({key.casefold() for key in record["sources"]}) != len(record["sources"]):
        raise ValueError(tr("恢复记录已损坏。"))
    for key, source in record["sources"].items():
        if validate_name(key) or not Path(source["path"]).is_absolute() or type(source["locked"]) is not bool:
            raise ValueError(tr("恢复记录已损坏。"))
    for path in record["disk"]:
        if not Path(path).is_absolute():
            raise ValueError(tr("恢复记录已损坏。"))
    for index, (parent, name, directory, kind, key, entry) in enumerate(record["nodes"]):
        kind = NodeKind(kind)
        if (type(parent) is not int or not -1 <= parent < index or type(directory) is not bool
                or (parent >= 0 and not record["nodes"][parent][2]) or validate_name(name)):
            raise ValueError(tr("恢复记录已损坏。"))
        if kind is NodeKind.ARCHIVE_ENTRY:
            if (key not in record["sources"] or not isinstance(entry, str) or (not entry and not directory)
                    or Path(entry).anchor or any(validate_name(part) for part in Path(entry).parts)):
                raise ValueError(tr("恢复记录已损坏。"))
        elif kind is NodeKind.VIRTUAL_DIR:
            if not directory:
                raise ValueError(tr("恢复记录已损坏。"))
        elif key not in record["disk"] or directory != (kind is NodeKind.DISK_DIR):
            raise ValueError(tr("恢复记录已损坏。"))
    return record


def restore_tree(session, record, sources: dict[str, SourceArchive], locations: dict, cancel=None):
    """Validate the complete tree before attaching it to a fresh workspace."""
    root = new_root()
    nodes = []
    wrappers = {}
    disk = {}
    changed = []
    original_paths = {source.archive_path for source in sources.values()}
    if len(original_paths) != len(sources):
        raise ValueError(tr("不能将多个来源定位到同一个压缩包。"))
    for parent, name, directory, raw_kind, key, entry in record["nodes"]:
        check_cancel(cancel)
        kind = NodeKind(raw_kind)
        ref = None
        if kind is NodeKind.ARCHIVE_ENTRY:
            source = sources[key]
            member = source.entry(entry)
            if not directory and (not member or member.is_dir):
                raise ValueError(tr("源包中缺少条目：{0}", entry))
            ref = SourceRef(kind, key, str(source.archive_path), entry,
                            archive_size=member.size if member and not directory else 0)
        elif kind in (NodeKind.DISK_FILE, NodeKind.DISK_DIR):
            if key not in disk:
                path = locations[key]
                future = start_scan(path, directory, cancel)
                if disk_signature(await_scan(future, cancel), cancel) != record["disk"][key]:
                    changed.append(path)
                disk[key] = SourceRef(kind, disk_path=str(path), baseline=future)
            ref = disk[key]
        node = TargetNode(name, directory, kind, ref)
        (root if parent == -1 else nodes[parent]).add(node)
        nodes.append(node)
        if kind is NodeKind.ARCHIVE_ENTRY and not entry:
            wrappers.setdefault(str(sources[key].archive_path).casefold(), node)
    for key, source in sources.items():
        source.check_source()
        resolved = str(source.archive_path).casefold()
        if resolved not in wrappers:
            # A flattened source still needs a wrapper for explicit re-import.
            wrappers[resolved] = session_wrapper(source)
    session.sources.update(sources)
    session._wrappers.update(wrappers)
    session.root.extend(list(root.children))
    return changed


def session_wrapper(source):
    from .imports import build_entry_subtree

    children = build_entry_subtree(source.listing.entries, source_id=source.source_id,
                                   archive_path=str(source.archive_path))
    return MergeSession._entry_dir_node(source, source.display_name, "", children)


class RecoveryStore:
    def __init__(self, folder: Path):
        self.folder = folder

    def keys(self):
        return sorted({p.name[:32] for p in self.folder.glob("*.json")
                       if re.fullmatch(r"[0-9a-f]{32}(?:\.previous)?\.json", p.name)})

    def paths(self, key):
        if not re.fullmatch(r"[0-9a-f]{32}", key):
            raise ValueError(key)
        return self.folder / f"{key}.json", self.folder / f"{key}.previous.json"

    def load(self, key):
        for path in self.paths(key):
            try:
                return decode(path.read_bytes())
            except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError, RecursionError):
                continue
        raise ValueError(tr("恢复记录已损坏。"))

    def write(self, key, record):
        payload = encode(record)
        decode(payload)
        current, previous = self.paths(key)
        self.folder.mkdir(parents=True, exist_ok=True)
        if self.folder.is_symlink() or self.folder.is_junction():
            raise OSError(tr("恢复目录不能是链接。"))
        stream = tempfile.NamedTemporaryFile(dir=self.folder, delete=False)
        candidate = Path(stream.name)
        try:
            with stream:
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            if current.exists():
                try:
                    decode(current.read_bytes())
                except (ValueError, KeyError, TypeError, IndexError, AttributeError, RecursionError):
                    pass
                else:
                    current.replace(previous)
            candidate.replace(current)
        finally:
            candidate.unlink(missing_ok=True)

    def discard(self, key):
        for path in reversed(self.paths(key)):
            path.unlink(missing_ok=True)
