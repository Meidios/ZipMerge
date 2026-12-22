"""Build only the archived Meidios probe, without packaging or installing ZipMerge."""

from build_release import build_update_probe


if __name__ == "__main__":
    raise SystemExit(0 if build_update_probe() else 1)
