"""Hold the verified Windows file open through the installer handoff."""

import ctypes
import os
from pathlib import Path


def open_installer(path: Path):
    if os.name != "nt":
        return path.open("rb")

    import msvcrt
    from ctypes import wintypes as w

    # GENERIC_READ, FILE_SHARE_READ only, OPEN_EXISTING, FILE_FLAG_OPEN_REPARSE_POINT.
    # No write or rename while the host hashes this file and hands it to the shell.
    kernel = ctypes.WinDLL("kernel32.dll", use_last_error=True)
    create = kernel.CreateFileW
    create.argtypes = (w.LPCWSTR, w.DWORD, w.DWORD, w.LPVOID, w.DWORD, w.DWORD, w.HANDLE)
    create.restype = w.HANDLE
    handle = create(str(path), 0x80000000, 1, None, 3, 0x00200000, None)
    if handle == w.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
    except OSError:
        kernel.CloseHandle(w.HANDLE(handle))
        raise
    return os.fdopen(fd, "rb")
