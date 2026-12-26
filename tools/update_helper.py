"""Separate PyInstaller entry point, no Qt or application event loop."""

import sys

from zipmerge.platform.update_helper import main

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
