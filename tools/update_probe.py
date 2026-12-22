"""Meidios.UpdateProbe.v1. No GUI, user settings, disk downloads or installer launch."""

import sys
from pathlib import Path

if not getattr(sys, "frozen", False):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from PySide6.QtCore import QCoreApplication, QEventLoop
from PySide6.QtNetwork import QNetworkAccessManager

from zipmerge import __version__
from zipmerge.core.updates import (
    CHANNEL, MAX_METADATA, PLATFORM, PRODUCT, InstallerDigest, build_policy, canonical, check_release,
)
from zipmerge.update_transport import get


def run(args, policy, read):
    if policy is None or args not in (["--meidios-update-probe-info"], ["--meidios-update-probe"]):
        raise ValueError("Missing configuration or invalid arguments")
    policy.version(__version__)
    report = dict(protocol="Meidios.UpdateProbe.v1", product=PRODUCT, platform=PLATFORM,
                  channel=CHANNEL, running=__version__)
    if args == ["--meidios-update-probe"]:
        data = bytearray()
        read(policy.base + "latest.json", MAX_METADATA, data.extend, asset=False)
        phase, release = check_release(bytes(data), __version__, policy)
        if phase == "obsolete":
            raise ValueError("Obsolete release")
        asset = release.installer
        if phase == "available":
            digest = InstallerDigest(asset)
            read(asset.url, asset.size, digest.update, asset=True)
            if not digest.valid():
                raise ValueError("Installer mismatch")
        report.update(phase=phase, version=release.version, downloaded=phase == "available",
                      file=asset.url.rsplit("/", 1)[1], size=asset.size, sha256=asset.sha256)
    return canonical(report) + b"\n"


def main():
    app = QCoreApplication([sys.argv[0]])
    manager = QNetworkAccessManager(app)

    def read(url, limit, consume, *, asset):
        loop = QEventLoop()
        def done(error, cancelled):
            loop.exit(1 if error or cancelled else 0)
        cancel = get(manager, url, limit, consume, done, asset=asset)
        if loop.exec() != 0:
            cancel(shutdown=True)
            raise ValueError("Transfer failed")

    try:
        sys.stdout.buffer.write(run(sys.argv[1:], build_policy(), read))
    except (OSError, ValueError, TypeError, RecursionError):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
