"""Stage the exact signed COS release for GitHub. Never sign or publish here."""

import hashlib
import http.client
import sys
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from zipmerge import __version__
from zipmerge.core.updates import InstallerDigest, MAX_METADATA, build_policy, github_notes, verify_manifest


def fetch(url, limit, consume):
    parts = urlsplit(url)
    if parts.scheme != "https":
        raise ValueError("Expected HTTPS")
    conn = http.client.HTTPSConnection(parts.hostname, timeout=30)
    try:
        conn.request("GET", parts.path, headers={"Accept-Encoding": "identity", "Cache-Control": "no-cache"})
        response = conn.getresponse()
        length = response.getheader("Content-Length")
        if response.status != 200 or (length and (not length.isdigit() or int(length) > limit)):
            raise ValueError("Invalid or unavailable COS candidate")
        count = 0
        while block := response.read(131072):
            count += len(block)
            if count > limit:
                raise ValueError("Oversized COS response")
            consume(block)
        if not count or (length and count != int(length)):
            raise ValueError("Incomplete COS response")
    finally:
        conn.close()


def stage(out, version, notes, policy, read=fetch):
    raw = bytearray()
    read(policy.base + "latest.json", MAX_METADATA, raw.extend)
    release = verify_manifest(bytes(raw), policy)
    if release.version != version:
        raise ValueError("Source version and signed candidate disagree")
    package = github_notes(notes, release.raw)
    asset = release.installer
    digest = InstallerDigest(asset)
    filename = asset.url.rsplit("/", 1)[1]
    out.mkdir(parents=True, exist_ok=False)
    partial = out / "download.part"
    with partial.open("xb") as stream:
        def consume(block):
            digest.update(block)
            stream.write(block)
        read(asset.url, asset.size, consume)
    with partial.open("rb") as stream:
        if not digest.valid() or hashlib.file_digest(stream, "sha256").hexdigest() != asset.sha256:
            raise ValueError("COS installer mismatch")
    partial.rename(out / filename)
    (out / "latest.json").write_bytes(release.raw)
    (out / "github.md").write_bytes(package.encode())


if __name__ == "__main__":
    notes = (ROOT / f"docs/releases/v{__version__}.md").read_text(encoding="utf-8")
    stage(ROOT / "build/signed-mirror", __version__, notes, build_policy())
