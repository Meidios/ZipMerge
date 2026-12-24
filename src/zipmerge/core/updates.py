"""Meidios.Update.v1 for the Windows x64 ZipMerge client and build probe."""

from __future__ import annotations

import base64
import hashlib
import json
import re
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from ..platform.cng import public_key, verify_p256

HOMEPAGE = "https://github.com/Meidios/ZipMerge"
GITHUB_API = "https://api.github.com/repos/Meidios/ZipMerge/releases/latest"
MAX_GITHUB = 1024 * 1024
GITHUB_MARKER = "<!-- Meidios.Update.v1 "
PRODUCT = "zipmerge"
PLATFORM = "windows-x64"
CHANNEL = "stable"
MAX_METADATA = 65536
MAX_INSTALLER = 2147483647
VERSION = r"(?:0|[1-9][0-9]{0,5})(?:\.(?:0|[1-9][0-9]{0,5})){2}"


@dataclass(frozen=True)
class UpdatePolicy:
    base: str
    public_blob: str = field(repr=False)
    max_bytes: int
    major: int
    include_zero_major: bool

    def __post_init__(self):
        if not isinstance(self.base, str):
            raise ValueError("Missing update URL")
        url = urlsplit(self.base)
        if not (re.fullmatch(r"https://[a-z0-9.-]+/(?:[a-zA-Z0-9_-]+/)*zipmerge/updates/", self.base)
                and url.hostname and type(self.max_bytes) is int and 0 < self.max_bytes <= MAX_INSTALLER
                and type(self.major) is int and 1 <= self.major <= 999999
                and type(self.include_zero_major) is bool and (not self.include_zero_major or self.major == 1)):
            raise ValueError("Invalid ZipMerge update policy")
        with public_key(self.public_blob):
            pass

    def version(self, text: str) -> tuple[int, ...]:
        if not isinstance(text, str) or not re.fullmatch(VERSION, text):
            raise ValueError("Invalid version")
        parts = tuple(map(int, text.split(".")))
        if parts[0] != self.major and not (parts[0] == 0 and self.include_zero_major):
            raise ValueError("Unsupported release line")
        return parts


def build_policy() -> UpdatePolicy | None:
    # Only a reviewed build-time binding can enable the feed. Never read it
    # from user preferences, a manifest, command-line arguments or the network.
    from .update_config import UPDATE_CONFIG
    if UPDATE_CONFIG is None:
        return None
    return UpdatePolicy(**UPDATE_CONFIG)


@dataclass(frozen=True)
class Installer:
    url: str
    size: int
    sha256: str


@dataclass(frozen=True)
class Release:
    version: str
    installer: Installer
    notes: str
    raw: bytes = field(repr=False)


def canonical(value: dict) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                      allow_nan=False).encode("utf-8")


def verify_manifest(raw: bytes, policy: UpdatePolicy) -> Release:
    if not isinstance(raw, bytes) or not 0 < len(raw) <= MAX_METADATA:
        raise ValueError("Invalid manifest length")
    info = json.loads(raw.decode("utf-8"))
    required = {"product", "platform", "channel", "version", "file", "size", "sha256", "signature"}
    if not isinstance(info, dict) or set(info) - {"changelog"} != required or canonical(info) + b"\n" != raw:
        raise ValueError("Invalid manifest encoding")
    version, size = info["version"], info["size"]
    policy.version(version)
    filename = f"ZipMerge-Setup-{version}.exe"
    lines = info.get("changelog", [])
    signature = info.pop("signature")
    if not (info["product"] == PRODUCT and info["platform"] == PLATFORM and info["channel"] == CHANNEL
            and info["file"] == filename and type(size) is int and 0 < size <= policy.max_bytes
            and isinstance(info["sha256"], str) and re.fullmatch("[0-9a-f]{64}", info["sha256"])
            and isinstance(lines, list) and len(lines) <= 64
            and all(isinstance(line, str) and len(line.encode("utf-8")) <= 4096 for line in lines)
            and isinstance(signature, str) and re.fullmatch("[0-9a-f]{128}", signature)):
        raise ValueError("Invalid manifest fields")
    verify_p256(policy.public_blob, b"Meidios.Update.v1\0" + canonical(info), bytes.fromhex(signature))
    url = f"{policy.base}releases/{version}/{filename}"
    return Release(version, Installer(url, size, info["sha256"]), "\n".join(lines), raw)


def check_release(raw: bytes, current: str, policy: UpdatePolicy) -> tuple[str, Release]:
    release = verify_manifest(raw, policy)
    latest, running = policy.version(release.version), policy.version(current)
    phase = "current" if latest == running else "available" if latest > running else "obsolete"
    return phase, release


class InstallerDigest:
    def __init__(self, asset: Installer):
        self.asset = asset
        self.digest = hashlib.sha256()
        self.received = 0

    def update(self, data: bytes):
        self.received += len(data)
        if self.received > self.asset.size:
            raise ValueError("Oversized installer")
        self.digest.update(data)

    def valid(self) -> bool:
        return self.received == self.asset.size and self.digest.hexdigest() == self.asset.sha256


def is_upgrade(previous: object, current: str) -> bool:
    return (isinstance(previous, str) and re.fullmatch(VERSION, previous) is not None
            and tuple(map(int, previous.split("."))) < tuple(map(int, current.split("."))))


def localized_notes(body: str, language: str) -> str:
    """Select a release's language section, leaving unsectioned author notes intact."""
    names = {"zh_CN": "简体中文", "zh_TW": "繁體中文", "en": "English"}
    headings = list(re.finditer(r"^##[ \t]+(简体中文|繁體中文|English)[ \t]*\r?$", body, re.M))
    sections = {m[1]: body[m.end():(headings[i+1].start() if i+1 < len(headings) else len(body))].strip()
                for i, m in enumerate(headings)}
    for name in (names.get(language), "简体中文" if language == "zh_TW" else "English", *sections):
        if sections.get(name):
            return sections[name]
    return body.strip()


def github_notes(notes: str, raw: bytes) -> str:
    """Carry the exact COS bytes inside the GitHub API response without URL indirection."""
    if GITHUB_MARKER in notes:
        raise ValueError("Duplicate update marker")
    # Older Qt Markdown viewers display raw HTML comments. Keep the signed
    # marker in the same link definition used by existing public releases.
    result = notes.rstrip() + "\n\n[zipmerge-update]: " + GITHUB_MARKER + base64.b64encode(raw).decode("ascii") + " -->\n"
    if len(result.encode()) > 125000:
        raise ValueError("Release notes too long")
    return result


def github_manifest(data: bytes) -> bytes:
    if len(data) > MAX_GITHUB:
        raise ValueError("Oversized GitHub response")
    info = json.loads(data.decode("utf-8"))
    if not isinstance(info, dict) or info.get("draft") is not False or info.get("prerelease") is not False:
        raise ValueError("Not a stable release")
    body = info.get("body")
    if not isinstance(body, str) or body.count(GITHUB_MARKER) != 1:
        raise ValueError("Missing signed manifest")
    encoded = body.split(GITHUB_MARKER)[1].rstrip()
    if not encoded.endswith(" -->"):
        raise ValueError("Invalid marker")
    raw = base64.b64decode(encoded[:-4], validate=True)
    if len(raw) > MAX_METADATA:
        raise ValueError("Oversized manifest")
    meta = json.loads(raw.decode("utf-8"))
    if not isinstance(meta, dict) or info.get("tag_name") != "v" + str(meta.get("version")):
        raise ValueError("Manifest and tag disagree")
    return raw


def github_installer(version: str) -> str:
    if not re.fullmatch(VERSION, version):
        raise ValueError("Invalid release tag")
    return f"{HOMEPAGE}/releases/download/v{version}/ZipMerge-Setup-{version}.exe"


def github_cdn(original: str, target: str) -> bool:
    """Only GitHub's one per-asset handoff, scoped to the numeric ZipMerge repository."""
    match = re.search(r"/download/v([^/]+)/", original)
    if not match or not re.fullmatch(VERSION, match[1]) or original != github_installer(match[1]):
        return False
    return bool(re.fullmatch(
        r"https://release-assets\.githubusercontent\.com/github-production-release-asset/1437910067/"
        r"[0-9a-fA-F-]{36}\?[^\s#\\]+", target))
