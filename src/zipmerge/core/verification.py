"""Compare an archive's tested contents with the approved output manifest."""

from dataclasses import dataclass
from pathlib import Path
from zlib import crc32

from zipmerge.i18n import tr
from ..engine import ArchiveError, list_with_info, test_archive
from .file_state import check_cancel


@dataclass(frozen=True)
class Member:
    size: int
    crc: str | None = None


def read_member(path: Path, cancel):
    size = checksum = 0
    with path.open("rb") as stream:
        while chunk := stream.read(1024 * 1024):
            check_cancel(cancel)
            size += len(chunk)
            checksum = crc32(chunk, checksum)
    return Member(size, f"{checksum:08X}")


def verify_candidate(path, expected, *, password=None, cancel=None, progress=None):
    check_cancel(cancel)
    if not test_archive(path, password=password, on_progress=progress, cancel=cancel, strict=True):
        raise ArchiveError(tr("压缩包完整性测试失败"))
    listing = list_with_info(path, password=password, cancel=cancel)
    parents = set()
    for name in expected:
        check_cancel(cancel)
        parents.update(str(p) for p in Path(name).parents if p != Path("."))
    seen = set()
    folded = set()
    for entry in listing.entries:
        check_cancel(cancel)
        name = entry.path
        key = name.casefold()
        if key in folded:
            raise ArchiveError(tr("压缩包内有重复路径：{0}", name))
        seen.add(name)
        folded.add(key)
        if entry.is_dir and name in parents:
            continue
        if name not in expected:
            raise ArchiveError(tr("压缩包内出现额外条目：{0}", name))
        member = expected[name]
        if entry.is_dir != (member is None):
            raise ArchiveError(tr("条目类型不一致：{0}", name))
        if member is not None:
            # 7z represents empty files without a data stream or CRC.
            if entry.size != member.size or (entry.size and member.crc and member.crc != entry.crc):
                raise ArchiveError(tr("文件大小或校验值不一致：{0}", name))
            if password and entry.size and not entry.encrypted:
                raise ArchiveError(tr("文件未加密：{0}", name))
    missing = expected.keys() - seen - parents
    if missing:
        raise ArchiveError(tr("压缩包内缺少：{0}", ", ".join(sorted(missing)[:8])))
    check_cancel(cancel)
