"""Group simultaneous allocations by physical volume."""

import shutil
from pathlib import Path

from zipmerge.i18n import tr


def check_space(allocations, warn=None):
    """Each allocation is (destination, required bytes, estimated additional bytes)."""
    volumes = {}
    for path, required, estimated in allocations:
        folder = Path(path).resolve()
        try:
            while not folder.exists() and folder != folder.parent:
                folder = folder.parent
            volume = folder.stat().st_dev or folder.anchor.casefold()
            free = shutil.disk_usage(folder).free
        except OSError:
            if warn:
                warn(tr("无法查询可用空间：{0}", path))
            continue
        if volume not in volumes:
            volumes[volume] = [[], free, 0, 0]
        item = volumes[volume]
        item[0].append(str(path))
        item[1] = min(free, item[1])
        item[2] += required
        item[3] += estimated

    for paths, free, required, estimated in volumes.values():
        if free >= required + estimated:
            continue
        need = required if free < required else required + estimated
        message = tr("磁盘空间不足：{0}。需要 {1} 字节，可用 {2} 字节，缺少 {3} 字节。",
                     " / ".join(paths), f"{need:,}", f"{free:,}", f"{need-free:,}")
        if free < required:
            raise OSError(message)
        if warn:
            warn(tr("按未压缩大小估算，{0}实际大小取决于压缩率。", message))


def candidate_bytes(size, count):
    # Include a margin for incompressible data, entry headers and final records.
    return size + size // 100 + count * 1024 + 65536


def check_layout_space(prepared, mappings, stage, output=None, warn=None):
    sizes = prepared.sizes()
    total = 0
    for item in mappings:
        if item.is_dir:
            continue
        ref = item.node.source
        if ref.disk_path:
            total += sizes[ref.disk_path]
        else:
            entry = prepared.archives[ref.source_id].entry(ref.entry_path)
            if entry is None or entry.is_dir:
                raise OSError(tr("源包中缺少条目：{0}", ref.entry_path))
            total += entry.size
    # Each unique extracted file is moved on the final reference. Earlier copies
    # and disk inputs grow the stage to exactly the expanded target byte count.
    allocations = [(stage, total, 0)]
    if output is not None:
        allocations.append((output, 0, candidate_bytes(total, len(mappings))))
    check_space(allocations, warn)
