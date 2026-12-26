"""Windows update protocol. The installer and host are derived, never supplied commands."""

import ctypes as c
import hashlib
import os
import subprocess
import sys
import time
from ctypes import wintypes as w
from pathlib import Path

from .. import __version__
from ..core.updates import MAX_METADATA, build_policy, check_release
from .installer import open_installer

READY = b"READY\n"
COMMIT = b"COMMIT\n"
CANCEL = b"CANCEL\n"
UNINSTALL = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\{9C1D6A2B-4E31-4F57-9A6E-7B0C5D83E142}_is1"


def file_version(path):
    api = c.WinDLL("version")
    size = api.GetFileVersionInfoSizeW(str(path), None)
    if not size:
        raise OSError("Missing version resource")
    data = c.create_string_buffer(size)
    ptr, length = c.POINTER(w.DWORD)(), w.UINT()
    if not (api.GetFileVersionInfoW(str(path), 0, size, data)
            and api.VerQueryValueW(data, "\\", c.byref(ptr), c.byref(length))
            and length.value >= 16 and ptr[0] == 0xFEEF04BD and ptr[3] & 65535 == 0):
        raise OSError("Invalid version resource")
    return f"{ptr[2] >> 16}.{ptr[2] & 65535}.{ptr[3] >> 16}"


def installed_host():
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, UNINSTALL) as key:
        folder = Path(winreg.QueryValueEx(key, "InstallLocation")[0])
    host = folder / "ZipMerge.exe"
    if not host.is_absolute() or host.resolve(strict=True) != host or not host.is_file():
        raise OSError("Invalid installation")
    return host


def check_host(host, version):
    if installed_host() != host or file_version(host) != version:
        raise ValueError("Installed version or location changed")


def process_image(api, handle):
    buf = c.create_unicode_buffer(32768)
    n = w.DWORD(len(buf))
    if not api.QueryFullProcessImageNameW(handle, 0, buf, c.byref(n)):
        raise c.WinError()
    return Path(buf.value)


def processes_gone(api, host):
    """Check for other invocations of this installation, including shell tasks."""
    class Entry(c.Structure):
        _fields_ = [("size", w.DWORD), ("usage", w.DWORD), ("pid", w.DWORD),
                    ("heap", c.c_size_t), ("module", w.DWORD), ("threads", w.DWORD),
                    ("parent", w.DWORD), ("priority", w.LONG), ("flags", w.DWORD),
                    ("name", w.WCHAR * 260)]

    api.CreateToolhelp32Snapshot.restype = w.HANDLE
    snap = w.HANDLE(api.CreateToolhelp32Snapshot(2, 0))
    if snap.value == w.HANDLE(-1).value:
        raise c.WinError()
    try:
        entry = Entry()
        entry.size = c.sizeof(entry)
        ok = api.Process32FirstW(snap, c.byref(entry))
        if not ok:
            raise c.WinError()
        while ok:
            if entry.name.lower() == host.name.lower():
                other = w.HANDLE(api.OpenProcess(0x1000, False, entry.pid))
                if other:
                    try:
                        if process_image(api, other) == host:
                            return False
                    finally:
                        api.CloseHandle(other)
                elif c.get_last_error() != 87:
                    return False
            ok = api.Process32NextW(snap, c.byref(entry))
        return c.get_last_error() == 18
    finally:
        api.CloseHandle(snap)


def await_exit(api, handle, host):
    if api.WaitForSingleObject(handle, 30000) != 0:
        return False
    code = w.DWORD()
    if not api.GetExitCodeProcess(handle, c.byref(code)) or code.value:
        return False
    deadline = time.monotonic() + 30
    while not processes_gone(api, host):
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.2)
    return True


def verify_package(stream, asset):
    stream.seek(0)
    if (os.fstat(stream.fileno()).st_size != asset.size or
            hashlib.file_digest(stream, "sha256").hexdigest() != asset.sha256):
        raise ValueError("Installer mismatch")


def fresh_env():
    return {**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"}


def install(host, package, version):
    c.windll.kernel32.SetDllDirectoryW(None)
    command = [str(package), "/SP-", "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART",
               "/RESTARTEXITCODE=9", "/NOCLOSEAPPLICATIONS", "/NORESTARTAPPLICATIONS",
               "/DIR=" + str(host.parent)]
    result = subprocess.run(command, cwd=host.parent, env=fresh_env(), stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if result.returncode:
        raise OSError("Installer did not complete")
    check_host(host, version)


def restart(host):
    c.windll.kernel32.SetDllDirectoryW(None)
    subprocess.Popen([str(host)], cwd=host.parent, env=fresh_env(), stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def run_transaction(host, folder, version, expected, policy, ready, committed, exited):
    """Hold the verified package across the entire two-phase handoff."""
    policy.version(version)
    package = folder / f"ZipMerge-Setup-{version}.exe"
    manifest = package.with_suffix(".json")
    with open_installer(manifest) as meta, open_installer(package) as stream:
        def verify():
            check_host(host, __version__)
            meta.seek(0)
            raw = meta.read(MAX_METADATA + 1)
            if hashlib.sha256(raw).hexdigest() != expected:
                raise ValueError("Manifest changed")
            phase, release = check_release(raw, __version__, policy)
            if phase != "available" or release.version != version or file_version(package) != version:
                raise ValueError("Invalid target")
            verify_package(stream, release.installer)

        verify()
        ready()
        if not committed() or not exited():
            return False
        verify()
        install(host, package, version)
    # install() has verified the new host. A short-lived Windows file lock
    # can still prevent removal, so startup also retries this version only.
    for path in (package, manifest):
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass
    return True


def main(args):
    if len(args) != 3 or not getattr(sys, "frozen", False):
        return 2
    pid, version, expected = args
    api = c.WinDLL("kernel32", use_last_error=True)
    api.OpenProcess.restype = w.HANDLE
    handle = w.HANDLE(api.OpenProcess(0x101000, False, int(pid)))
    if not handle:
        return 2
    folder = Path(sys.executable).resolve().parent
    submitted = False

    def ready():
        sys.stdout.buffer.write(READY)
        sys.stdout.buffer.flush()

    def committed():
        nonlocal submitted
        import msvcrt
        # An orphaned or wedged host must not keep the package locked.
        pipe = w.HANDLE(msvcrt.get_osfhandle(sys.stdin.fileno()))
        available = w.DWORD()
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            if not api.PeekNamedPipe(pipe, None, 0, None, c.byref(available), None):
                break
            if available.value:
                submitted = sys.stdin.buffer.read1(16) == COMMIT
                break
            time.sleep(0.03)
        return submitted

    try:
        host = process_image(api, handle)
        success = run_transaction(host, folder, version, expected, build_policy(), ready, committed,
                                  lambda: await_exit(api, handle, host))
        if not success:
            return 3
        restart(host)
        return 0
    except (OSError, ValueError, TypeError, RecursionError, subprocess.SubprocessError):
        if submitted:
            # The old installation stays usable on an aborted/failed installation.
            try:
                check_host(host, __version__)
                restart(host)
            except (OSError, ValueError):
                pass
        return 4
    finally:
        api.CloseHandle(handle)
