"""Capture the inputs once, before conflict resolution, and recheck before commit."""

from dataclasses import dataclass, replace
from pathlib import Path

from zipmerge.i18n import tr
from ..engine import list_with_info
from .file_state import DiskSnapshot, FileState, SourceChanged, await_scan, check_cancel, check_disk, start_scan
from .nodes import NodeKind, SourceRef
from .plan import Mapping, build_export_plan
from .session import SourceArchive


@dataclass
class PreparedInputs:
    mappings: list[Mapping]
    disk: dict[SourceRef, DiskSnapshot]
    archives: dict[str, SourceArchive]

    def check(self, cancel=None):
        for source in self.archives.values():
            check_cancel(cancel)
            source.check_source()
        for ref, snapshot in self.disk.items():
            if check_disk(ref, cancel) != snapshot:
                raise SourceChanged(ref.disk_path)

    def sizes(self):
        return {str(Path(ref.disk_path) / name): state.size
                for ref, snapshot in self.disk.items() for name, state in snapshot.files.items()}


def prepare_inputs(root, sources, cancel=None):
    disk = {}
    mappings = build_export_plan(root, expand_disk_dirs=True, cancel=cancel, snapshots=disk)
    archives = {}
    for item in mappings:
        if item.source_id and item.source_id not in archives:
            source = sources.get(item.source_id)
            if source is None:
                raise OSError(tr("找不到源压缩包记录：{0}", item.source_id))
            source.check_source()
            archives[item.source_id] = source
    return PreparedInputs(mappings, disk, archives)


def refresh_inputs(session, cancel=None, changes=None):
    """Stage changes separately so a missing or ambiguous entry aborts the whole refresh."""
    archives = {}
    refs = {}
    for node in session.root.walk():
        check_cancel(cancel)
        ref = node.source
        if not ref or ref in refs:
            continue
        if ref.disk_path:
            future = start_scan(Path(ref.disk_path), ref.kind is NodeKind.DISK_DIR, cancel)
            updated = replace(ref, baseline=future)
            actual = await_scan(future, cancel)
            if changes is not None:
                try:
                    before = await_scan(ref.baseline, cancel) if ref.baseline else None
                except OSError:
                    before = None
                if before != actual:
                    path = Path(ref.disk_path)
                    changes.add(path)
                    if before and ref.kind is NodeKind.DISK_DIR:
                        for name in before.files.keys() | actual.files.keys():
                            check_cancel(cancel)
                            if before.files.get(name) != actual.files.get(name):
                                changes.add(path / name)
            refs[ref] = updated
        elif ref.source_id:
            key = ref.source_id
            source = session.sources[key]
            if key not in archives:
                before = FileState.read(source.archive_path)
                if changes is not None and before != source.baseline:
                    changes.add(source.archive_path)
                listing = list_with_info(source.archive_path, source.password, cancel=cancel)
                if len({e.path.casefold() for e in listing.entries}) != len(listing.entries):
                    raise OSError(tr("来源含有重名条目：{0}", source.archive_path))
                archives[key] = replace(source, listing=listing, baseline=before)
                archives[key].check_source()
            if not node.is_dir:
                entry = archives[key].entry(ref.entry_path)
                if not entry or entry.is_dir:
                    raise OSError(tr("源包中缺少条目：{0}", ref.entry_path))
                refs[ref] = replace(ref, archive_size=entry.size)
    return archives, refs


def apply_refresh(session, archives, refs):
    session.sources.update(archives)
    session.undo.invalidate_revisions()
    for node in session.root.walk():
        if node.source in refs:
            node.source = refs[node.source]
            if node.parent:
                node.parent._invalidate_summary()
    session.notify_change()
