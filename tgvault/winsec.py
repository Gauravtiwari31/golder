"""Windows bits used through ctypes: DPAPI, drive letters, child processes."""
from __future__ import annotations

import ctypes
import string
from ctypes import wintypes


class _Blob(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_char))]


def _dpapi(name: str, data: bytes) -> bytes:
    src, out = _Blob(len(data), ctypes.create_string_buffer(data, len(data))), _Blob()
    no_ui = 1
    if not getattr(ctypes.windll.crypt32, name)(ctypes.byref(src), None, None, None, None, no_ui, ctypes.byref(out)):
        raise OSError("Windows could not process the saved key")
    try:
        return ctypes.string_at(out.data, out.size)
    finally:
        ctypes.windll.kernel32.LocalFree(out.data)


def protect(data: bytes) -> bytes:
    """Encrypt so that only this Windows user on this PC can read it back."""
    return _dpapi("CryptProtectData", data)


def unprotect(data: bytes) -> bytes:
    return _dpapi("CryptUnprotectData", data)


def free_letters() -> list[str]:
    used = ctypes.windll.kernel32.GetLogicalDrives()
    return [c for i, c in enumerate(string.ascii_uppercase) if i > 2 and not used >> i & 1]


def mapped_to(letter: str) -> str | None:
    """Network path behind a drive letter, or None."""
    buf, size = ctypes.create_unicode_buffer(1024), wintypes.DWORD(1024)
    ok = ctypes.windll.mpr.WNetGetConnectionW(f"{letter}:", buf, ctypes.byref(size)) == 0
    return buf.value if ok else None


class _JobLimits(ctypes.Structure):     # JOBOBJECT_EXTENDED_LIMIT_INFORMATION
    _fields_ = [("times", ctypes.c_int64 * 2), ("flags", wintypes.DWORD), ("working_set", ctypes.c_size_t * 2),
                ("active", wintypes.DWORD), ("affinity", ctypes.c_size_t), ("priority", wintypes.DWORD * 2),
                ("io", ctypes.c_uint64 * 6), ("memory", ctypes.c_size_t * 4)]


_job = None


def die_with_me(pid: int) -> None:
    """Windows ends process `pid` when this process ends, even after a crash."""
    global _job
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateJobObjectW.restype = k.OpenProcess.restype = wintypes.HANDLE
    k.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    k.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    if _job is None:
        _job = k.CreateJobObjectW(None, None)
        limits = _JobLimits(flags=0x2000)                   # KILL_ON_JOB_CLOSE
        k.SetInformationJobObject(_job, 9, ctypes.byref(limits), ctypes.sizeof(limits))
    proc = k.OpenProcess(0x0101, False, pid)                # SET_QUOTA | TERMINATE
    if not proc or not k.AssignProcessToJobObject(_job, proc):
        raise OSError(ctypes.get_last_error(), "could not tie the child process to this app")
    k.CloseHandle(proc)
