"""Windows sandbox: the tool runs in an AppContainer, the same isolation browsers use for their renderer processes.

An AppContainer process has no network (no capabilities are granted), can read and write only folders whose access list
names its container, and cannot read the user's profile, other drives' user data, or credentials. The container is
created per user and reused; access is granted to it on exactly two kinds of folder: the output folder (read and write)
and the folders the tool itself lives in (read and execute). A job object kills the whole process tree on timeout and
when the scan ends. Everything here is ctypes over documented Win32 calls, with no extra dependency.

Only importable and usable on Windows; `available()` is False elsewhere and when the container cannot start.
"""
from __future__ import annotations

import ctypes
import os
import subprocess  # nosec B404 - icacls with a fixed argument list
import sys
import threading
from ctypes import wintypes as wt
from pathlib import Path

CONTAINER_NAME = "aletheore.exact-edges.sandbox"

if sys.platform == "win32":  # pragma: no cover - exercised on Windows CI
    _userenv = ctypes.WinDLL("userenv", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)

    PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES = 0x00020009
    EXTENDED_STARTUPINFO_PRESENT = 0x00080000
    CREATE_UNICODE_ENVIRONMENT = 0x00000400
    CREATE_NO_WINDOW = 0x08000000
    CREATE_SUSPENDED = 0x00000004
    STARTF_USESTDHANDLES = 0x00000100
    HANDLE_FLAG_INHERIT = 0x00000001
    JobObjectExtendedLimitInformation = 9
    JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000
    WAIT_TIMEOUT = 0x102
    INFINITE = 0xFFFFFFFF

    class SECURITY_CAPABILITIES(ctypes.Structure):
        _fields_ = [("AppContainerSid", ctypes.c_void_p), ("Capabilities", ctypes.c_void_p),
                    ("CapabilityCount", wt.DWORD), ("Reserved", wt.DWORD)]

    class STARTUPINFOW(ctypes.Structure):
        _fields_ = [("cb", wt.DWORD), ("lpReserved", wt.LPWSTR), ("lpDesktop", wt.LPWSTR), ("lpTitle", wt.LPWSTR),
                    ("dwX", wt.DWORD), ("dwY", wt.DWORD), ("dwXSize", wt.DWORD), ("dwYSize", wt.DWORD),
                    ("dwXCountChars", wt.DWORD), ("dwYCountChars", wt.DWORD), ("dwFillAttribute", wt.DWORD),
                    ("dwFlags", wt.DWORD), ("wShowWindow", wt.WORD), ("cbReserved2", wt.WORD),
                    ("lpReserved2", ctypes.c_void_p), ("hStdInput", wt.HANDLE), ("hStdOutput", wt.HANDLE),
                    ("hStdError", wt.HANDLE)]

    class STARTUPINFOEXW(ctypes.Structure):
        _fields_ = [("StartupInfo", STARTUPINFOW), ("lpAttributeList", ctypes.c_void_p)]

    class PROCESS_INFORMATION(ctypes.Structure):
        _fields_ = [("hProcess", wt.HANDLE), ("hThread", wt.HANDLE), ("dwProcessId", wt.DWORD), ("dwThreadId", wt.DWORD)]

    class SECURITY_ATTRIBUTES(ctypes.Structure):
        _fields_ = [("nLength", wt.DWORD), ("lpSecurityDescriptor", ctypes.c_void_p), ("bInheritHandle", wt.BOOL)]

    class IO_COUNTERS(ctypes.Structure):
        _fields_ = [(n, ctypes.c_ulonglong) for n in ("ReadOps", "WriteOps", "OtherOps", "ReadBytes", "WriteBytes", "OtherBytes")]

    class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_longlong), ("PerJobUserTimeLimit", ctypes.c_longlong),
                    ("LimitFlags", wt.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wt.DWORD),
                    ("Affinity", ctypes.c_size_t), ("PriorityClass", wt.DWORD), ("SchedulingClass", wt.DWORD)]

    class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
        _fields_ = [("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION), ("IoInfo", IO_COUNTERS),
                    ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]

    _userenv.CreateAppContainerProfile.argtypes = [wt.LPCWSTR, wt.LPCWSTR, wt.LPCWSTR, ctypes.c_void_p, wt.DWORD,
                                                   ctypes.POINTER(ctypes.c_void_p)]
    _userenv.CreateAppContainerProfile.restype = ctypes.c_long
    _userenv.DeriveAppContainerSidFromAppContainerName.argtypes = [wt.LPCWSTR, ctypes.POINTER(ctypes.c_void_p)]
    _userenv.DeriveAppContainerSidFromAppContainerName.restype = ctypes.c_long
    _advapi32.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(wt.LPWSTR)]
    _advapi32.ConvertSidToStringSidW.restype = wt.BOOL
    _advapi32.FreeSid.argtypes = [ctypes.c_void_p]
    _kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    _kernel32.CreatePipe.argtypes = [ctypes.POINTER(wt.HANDLE), ctypes.POINTER(wt.HANDLE),
                                     ctypes.POINTER(SECURITY_ATTRIBUTES), wt.DWORD]
    _kernel32.SetHandleInformation.argtypes = [wt.HANDLE, wt.DWORD, wt.DWORD]
    _kernel32.InitializeProcThreadAttributeList.argtypes = [ctypes.c_void_p, wt.DWORD, wt.DWORD, ctypes.POINTER(ctypes.c_size_t)]
    _kernel32.UpdateProcThreadAttribute.argtypes = [ctypes.c_void_p, wt.DWORD, ctypes.c_size_t, ctypes.c_void_p,
                                                    ctypes.c_size_t, ctypes.c_void_p, ctypes.c_void_p]
    _kernel32.DeleteProcThreadAttributeList.argtypes = [ctypes.c_void_p]
    _kernel32.CreateProcessW.argtypes = [wt.LPCWSTR, wt.LPWSTR, ctypes.c_void_p, ctypes.c_void_p, wt.BOOL, wt.DWORD,
                                         ctypes.c_void_p, wt.LPCWSTR, ctypes.POINTER(STARTUPINFOEXW),
                                         ctypes.POINTER(PROCESS_INFORMATION)]
    _kernel32.CreateProcessW.restype = wt.BOOL
    _kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wt.LPCWSTR]
    _kernel32.CreateJobObjectW.restype = wt.HANDLE
    _kernel32.SetInformationJobObject.argtypes = [wt.HANDLE, ctypes.c_int, ctypes.c_void_p, wt.DWORD]
    _kernel32.AssignProcessToJobObject.argtypes = [wt.HANDLE, wt.HANDLE]
    _kernel32.ResumeThread.argtypes = [wt.HANDLE]
    _kernel32.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]
    _kernel32.TerminateJobObject.argtypes = [wt.HANDLE, wt.UINT]
    _kernel32.GetExitCodeProcess.argtypes = [wt.HANDLE, ctypes.POINTER(wt.DWORD)]
    _kernel32.ReadFile.argtypes = [wt.HANDLE, ctypes.c_void_p, wt.DWORD, ctypes.POINTER(wt.DWORD), ctypes.c_void_p]
    _kernel32.CloseHandle.argtypes = [wt.HANDLE]


class WindowsSandboxError(RuntimeError):
    pass


def container_sid() -> str:
    """The container's SID as a string, creating the container the first time."""
    sid = ctypes.c_void_p()
    _userenv.CreateAppContainerProfile(CONTAINER_NAME, "Aletheore exact edges", "Runs code analysis tools with no network",
                                       None, 0, ctypes.byref(sid))  # an existing container is fine: derived below
    if sid.value:
        _advapi32.FreeSid(sid)
    sid = ctypes.c_void_p()
    if _userenv.DeriveAppContainerSidFromAppContainerName(CONTAINER_NAME, ctypes.byref(sid)) != 0:
        raise WindowsSandboxError("cannot derive the AppContainer SID")
    text = wt.LPWSTR()
    try:
        if not _advapi32.ConvertSidToStringSidW(sid, ctypes.byref(text)):
            raise WindowsSandboxError("cannot read the AppContainer SID")
        return text.value
    finally:
        if text:
            _kernel32.LocalFree(ctypes.cast(text, ctypes.c_void_p))
        _advapi32.FreeSid(sid)


def grant(path: Path, sid: str, write: bool) -> None:
    """Give the container read+execute (or full) access to `path` and everything below it."""
    rights = "(OI)(CI)F" if write else "(OI)(CI)RX"
    done = subprocess.run(["icacls", str(path), "/grant", f"*{sid}:{rights}", "/C", "/Q"],  # nosec B603 B607
                          capture_output=True, text=True, encoding="utf-8", errors="replace",
                          check=False, timeout=300)
    if done.returncode != 0:
        raise WindowsSandboxError(f"could not grant the container access to {path}")


def _env_block(env: dict) -> ctypes.Array:
    items = sorted((str(k), str(v)) for k, v in env.items())
    text = "".join(f"{k}={v}\0" for k, v in items) + "\0"
    return ctypes.create_unicode_buffer(text, len(text))


def run(argv: list[str], cwd: Path, env: dict, timeout: float | None, sid_string: str) -> subprocess.CompletedProcess:
    """Run `argv` in the container and return a CompletedProcess with text output. Raises subprocess.TimeoutExpired."""
    sid = ctypes.c_void_p()
    if _userenv.DeriveAppContainerSidFromAppContainerName(CONTAINER_NAME, ctypes.byref(sid)) != 0:
        raise WindowsSandboxError("cannot derive the AppContainer SID")
    caps = SECURITY_CAPABILITIES(sid, None, 0, 0)
    size = ctypes.c_size_t(0)
    _kernel32.InitializeProcThreadAttributeList(None, 1, 0, ctypes.byref(size))
    attr_buf = ctypes.create_string_buffer(size.value)
    if not _kernel32.InitializeProcThreadAttributeList(attr_buf, 1, 0, ctypes.byref(size)):
        raise WindowsSandboxError("cannot build the process attribute list")
    handles: list = []
    job = None
    try:
        if not _kernel32.UpdateProcThreadAttribute(attr_buf, 0, PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES,
                                                   ctypes.byref(caps), ctypes.sizeof(caps), None, None):
            raise WindowsSandboxError("cannot attach the container to the process")
        sa = SECURITY_ATTRIBUTES(ctypes.sizeof(SECURITY_ATTRIBUTES), None, True)
        pipes = {}
        for name in ("out", "err"):
            r, w = wt.HANDLE(), wt.HANDLE()
            if not _kernel32.CreatePipe(ctypes.byref(r), ctypes.byref(w), ctypes.byref(sa), 0):
                raise WindowsSandboxError("cannot create a pipe")
            _kernel32.SetHandleInformation(r, HANDLE_FLAG_INHERIT, 0)  # only the child's end is inherited
            pipes[name] = (r, w)
            handles += [r, w]
        si = STARTUPINFOEXW()
        si.StartupInfo.cb = ctypes.sizeof(si)
        si.StartupInfo.dwFlags = STARTF_USESTDHANDLES
        si.StartupInfo.hStdOutput = pipes["out"][1]
        si.StartupInfo.hStdError = pipes["err"][1]
        si.lpAttributeList = ctypes.cast(attr_buf, ctypes.c_void_p)
        pi = PROCESS_INFORMATION()
        cmdline = ctypes.create_unicode_buffer(subprocess.list2cmdline(argv))
        flags = EXTENDED_STARTUPINFO_PRESENT | CREATE_UNICODE_ENVIRONMENT | CREATE_NO_WINDOW | CREATE_SUSPENDED
        if not _kernel32.CreateProcessW(None, cmdline, None, None, True, flags, _env_block(env), str(cwd),
                                        ctypes.byref(si), ctypes.byref(pi)):
            raise OSError(ctypes.get_last_error(), "CreateProcessW failed in the sandbox")
        handles += [pi.hProcess, pi.hThread]
        job = _kernel32.CreateJobObjectW(None, None)
        info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        _kernel32.SetInformationJobObject(job, JobObjectExtendedLimitInformation, ctypes.byref(info), ctypes.sizeof(info))
        _kernel32.AssignProcessToJobObject(job, pi.hProcess)
        for name in ("out", "err"):  # the parent's copy of the write ends must close or the reads never end
            _kernel32.CloseHandle(pipes[name][1])
            handles.remove(pipes[name][1])
        chunks: dict[str, list[bytes]] = {"out": [], "err": []}

        def drain(name: str) -> None:
            buf = ctypes.create_string_buffer(65536)
            got = wt.DWORD()
            while _kernel32.ReadFile(pipes[name][0], buf, 65536, ctypes.byref(got), None) and got.value:
                chunks[name].append(buf.raw[: got.value])

        threads = [threading.Thread(target=drain, args=(n,), daemon=True) for n in ("out", "err")]
        for t in threads:
            t.start()
        _kernel32.ResumeThread(pi.hThread)
        wait_ms = INFINITE if timeout is None else int(timeout * 1000)
        if _kernel32.WaitForSingleObject(pi.hProcess, wait_ms) == WAIT_TIMEOUT:
            _kernel32.TerminateJobObject(job, 1)
            for t in threads:
                t.join(5)
            raise subprocess.TimeoutExpired(argv, timeout or 0)
        for t in threads:
            t.join(10)
        code = wt.DWORD()
        _kernel32.GetExitCodeProcess(pi.hProcess, ctypes.byref(code))
        decode = lambda parts: b"".join(parts).decode("utf-8", "replace")  # noqa: E731
        return subprocess.CompletedProcess(argv, int(code.value), decode(chunks["out"]), decode(chunks["err"]))
    finally:
        if job:
            _kernel32.TerminateJobObject(job, 1)
            _kernel32.CloseHandle(job)
        for h in handles:
            _kernel32.CloseHandle(h)
        _kernel32.DeleteProcThreadAttributeList(attr_buf)
        _advapi32.FreeSid(sid)
