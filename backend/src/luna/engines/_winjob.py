"""Best-effort Windows Job Object helper.

Assigning the ``whisper-server`` child process to a job object with
``JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`` makes Windows terminate it when the LUNA
process dies, even if the server was killed abruptly (no Ctrl+C, crash, Task
Manager). Without this, a hard-killed backend could leave an idle whisper-server
holding GPU memory until reboot.

On non-Windows platforms this is a no-op. Failures are ignored: the helper only
adds robustness and must never prevent the engine from starting.
"""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys
from typing import Any

_JOB_HANDLE: Any = None


def _create_job() -> Any:
    global _JOB_HANDLE
    if _JOB_HANDLE is not None:
        return _JOB_HANDLE
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    kernel32.SetInformationJobObject.restype = wintypes.BOOL
    kernel32.SetInformationJobObject.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
    ]
    kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
    kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]

    class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_int64),
            ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class IO_COUNTERS(ctypes.Structure):
        _fields_ = [
            ("ReadOperationCount", ctypes.c_uint64),
            ("WriteOperationCount", ctypes.c_uint64),
            ("OtherOperationCount", ctypes.c_uint64),
            ("ReadTransferCount", ctypes.c_uint64),
            ("WriteTransferCount", ctypes.c_uint64),
            ("OtherTransferCount", ctypes.c_uint64),
        ]

    class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION),
            ("IoInfo", IO_COUNTERS),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    handle = kernel32.CreateJobObjectW(None, None)
    if not handle:
        raise OSError(ctypes.get_last_error(), "CreateJobObjectW failed")
    info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
    info.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if not kernel32.SetInformationJobObject(handle, 9, ctypes.byref(info), ctypes.sizeof(info)):
        raise OSError(ctypes.get_last_error(), "SetInformationJobObject failed")
    kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    _JOB_HANDLE = (handle, kernel32)
    return _JOB_HANDLE


def assign_to_kill_on_close_job(proc: subprocess.Popen) -> bool:
    """Attach ``proc`` to the process-wide kill-on-close job. Returns True on success."""
    if os.name != "nt":  # pragma: no cover - Windows only
        return False
    try:
        job = _create_job()
        handle, kernel32 = job
        process_handle = getattr(proc, "_handle", None)
        if not process_handle:
            return False
        return bool(kernel32.AssignProcessToJobObject(handle, int(process_handle)))
    except Exception as exc:  # pragma: no cover - depends on host job configuration
        print(f"[luna] aviso: no se pudo asociar whisper-server al Job Object: {exc}", file=sys.stderr)
        return False
