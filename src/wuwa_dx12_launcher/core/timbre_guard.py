"""Run Timbre's intake while the game is running.

Timbre refuses to take its library in when it believes the game is running:

    the game is running. Close it first. Not taken: <path>

The check is name based: Timbre's embedded wuwa profile names the wrapper
(``start = "Wuthering Waves.exe"``) and the client
(``client = "Client/Binaries/Win64/Client-Win64-Shipping.exe"``), and it looks
for either in the process list.  While the process is still suspended, this
module overwrites those two values in the child's mapped ``.rdata`` with a
name no process can have.  The check then finds nothing, while every other
process lookup (single instance, WebView2, ...) still works.

Why not hook ``CreateToolhelp32Snapshot``: the game tick is not the only
caller.  Replacing the whole snapshot made some startups wait for a
"second instance" that never existed, which looked like a random hang.
Patch the two strings instead; it is deterministic, happens before the first
instruction, and touches neither the process list nor the network.

Nothing on disk is modified: the write lands in the child's private copy of
the mapped image, so the pinned timbre.exe and its hash stay valid.
"""

from __future__ import annotations

import ctypes
import os
import re
import struct
import threading
import time
from ctypes import wintypes
from dataclasses import dataclass, field
from pathlib import Path

from . import startup_log

_INTAKE_DONE = re.compile(r"intake\s+took")
_CREATE_SUSPENDED = 0x00000004
_CREATE_NO_WINDOW = 0x08000000
# A wide-character environment block is only accepted with this flag; without
# it CreateProcessW fails with ERROR_INVALID_PARAMETER (87).
_CREATE_UNICODE_ENVIRONMENT = 0x00000400
_PROCESS_VM_READ = 0x0010
_PROCESS_VM_WRITE = 0x0020
_PROCESS_VM_OPERATION = 0x0008
_PROCESS_QUERY_INFORMATION = 0x0400
_PAGE_READWRITE = 0x04

# The two profile lines the game check reads.  The value between the quotes is
# replaced in the suspended child.
_GAME_LINES = (
    b'start = "Wuthering Waves.exe"',
    b'client = "Client/Binaries/Win64/Client-Win64-Shipping.exe"',
)


class STARTUPINFOW(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("lpReserved", wintypes.LPWSTR),
        ("lpDesktop", wintypes.LPWSTR),
        ("lpTitle", wintypes.LPWSTR),
        ("dwX", wintypes.DWORD),
        ("dwY", wintypes.DWORD),
        ("dwXSize", wintypes.DWORD),
        ("dwYSize", wintypes.DWORD),
        ("dwXCountChars", wintypes.DWORD),
        ("dwYCountChars", wintypes.DWORD),
        ("dwFillAttribute", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("wShowWindow", wintypes.WORD),
        ("cbReserved2", wintypes.WORD),
        ("lpReserved2", ctypes.POINTER(ctypes.c_byte)),
        ("hStdInput", wintypes.HANDLE),
        ("hStdOutput", wintypes.HANDLE),
        ("hStdError", wintypes.HANDLE),
    ]


class PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("hProcess", wintypes.HANDLE),
        ("hThread", wintypes.HANDLE),
        ("dwProcessId", wintypes.DWORD),
        ("dwThreadId", wintypes.DWORD),
    ]


class PROCESS_BASIC_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("Reserved1", ctypes.c_void_p),
        ("PebBaseAddress", ctypes.c_void_p),
        ("Reserved2", ctypes.c_void_p * 2),
        ("UniqueProcessId", ctypes.c_void_p),
        ("Reserved3", ctypes.c_void_p),
    ]


@dataclass
class GuardReport:
    ok: bool = False
    reason: str = ""
    exe: str = ""
    pid: int = 0
    image_base: int = 0
    patched: list[str] = field(default_factory=list)
    log: str = ""
    waited_ms: int = 0

    def summary(self) -> str:
        if not self.ok:
            return f"Timbre 热导入失败：{self.reason or '未知原因'}"
        return f"Timbre 热导入完成（{self.waited_ms} ms）"


# --------------------------------------------------------------------------- PE
def _sections(data: bytes) -> tuple[int, list[tuple[str, int, int, int, int]]]:
    pe = struct.unpack_from("<I", data, 0x3C)[0]
    count = struct.unpack_from("<H", data, pe + 6)[0]
    size_opt = struct.unpack_from("<H", data, pe + 20)[0]
    start = pe + 24 + size_opt
    sections: list[tuple[str, int, int, int, int]] = []
    for index in range(count):
        offset = start + index * 40
        name = data[offset : offset + 8].rstrip(b"\0").decode(errors="replace")
        vsize, rva, rsize, raw = struct.unpack_from("<IIII", data, offset + 8)
        sections.append((name, rva, vsize, raw, rsize))
    return pe, sections


def _file_to_rva(
    offset: int, sections: list[tuple[str, int, int, int, int]]
) -> int | None:
    for _name, va, _vsize, raw, rsize in sections:
        if raw <= offset < raw + rsize:
            return va + (offset - raw)
    return None


@dataclass
class StringPatch:
    rva: int
    expected: bytes
    replacement: bytes
    label: str


def game_string_patches(exe: Path) -> list[StringPatch]:
    """Locate the two game-name values in the embedded wuwa profile."""
    try:
        data = exe.read_bytes()
    except OSError:
        return []
    try:
        _pe, sections = _sections(data)
    except (struct.error, IndexError, ValueError):
        return []
    patches: list[StringPatch] = []
    for line in _GAME_LINES:
        offset = data.find(line)
        if offset < 0:
            continue
        left = line.find(b'"')
        right = line.rfind(b'"')
        if left < 0 or right <= left:
            continue
        value = line[left + 1 : right]
        rva = _file_to_rva(offset + left + 1, sections)
        if rva is None:
            continue
        label = "start" if line.startswith(b"start") else "client"
        patches.append(
            StringPatch(rva=rva, expected=value, replacement=b"z" * len(value), label=label)
        )
    return patches


# --------------------------------------------------------------------------- kernel32
def _kernel32():
    return ctypes.WinDLL("kernel32", use_last_error=True)


def _environment_block(env: dict[str, str]) -> ctypes.Array:
    parts = [f"{key}={value}" for key, value in env.items() if "\0" not in key]
    blob = "\0".join(parts) + "\0\0"
    return ctypes.create_unicode_buffer(blob, len(blob))


def _open_process(k32, pid: int) -> int:
    handle = k32.OpenProcess(
        _PROCESS_VM_READ
        | _PROCESS_VM_WRITE
        | _PROCESS_VM_OPERATION
        | _PROCESS_QUERY_INFORMATION,
        False,
        pid,
    )
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    return handle


def _peb_image_base(k32, handle: int) -> int:
    ntdll = ctypes.WinDLL("ntdll")
    info = PROCESS_BASIC_INFORMATION()
    returned = ctypes.c_ulong()
    status = ntdll.NtQueryInformationProcess(
        handle, 0, ctypes.byref(info), ctypes.sizeof(info), ctypes.byref(returned)
    )
    if status != 0:
        raise OSError(f"NtQueryInformationProcess={status:#x}")
    address = ctypes.c_void_p()
    got = ctypes.c_size_t()
    if not k32.ReadProcessMemory(
        handle,
        ctypes.c_void_p(info.PebBaseAddress + 0x10),
        ctypes.byref(address),
        8,
        ctypes.byref(got),
    ):
        raise ctypes.WinError(ctypes.get_last_error())
    return address.value or 0


def _writable_page(k32, handle: int, address: int) -> None:
    old = wintypes.DWORD()
    page = address & ~0xFFF
    if not k32.VirtualProtectEx(
        handle, ctypes.c_void_p(page), 0x2000, _PAGE_READWRITE, ctypes.byref(old)
    ):
        raise ctypes.WinError(ctypes.get_last_error())


def _hide_windows_for(
    pid: int, seconds: float = 6.0, stop: threading.Event | None = None
) -> None:
    try:
        user32 = ctypes.windll.user32
    except Exception:
        return
    enum_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def callback(hwnd, _lparam):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid:
            user32.ShowWindow(hwnd, 0)
        return True

    ref = enum_proc(callback)
    deadline = time.monotonic() + max(0.5, seconds)
    while time.monotonic() < deadline:
        if stop is not None and stop.is_set():
            return
        user32.EnumWindows(ref, 0)
        time.sleep(0.2)


# --------------------------------------------------------------------------- runner
class TimbreGuardRunner:
    """``shadow_intake`` runner that starts Timbre with its game names hidden."""

    def __init__(self, exe: Path | str, *, hide_windows: bool = True) -> None:
        self.exe = Path(exe)
        self.hide_windows = hide_windows
        self.last = GuardReport(exe=str(self.exe))
        self._cancel = threading.Event()
        self._process_handle = 0

    def cancel(self) -> None:
        """Stop waiting and end the Timbre this runner started."""
        self._cancel.set()
        handle = self._process_handle
        if handle:
            try:
                _kernel32().TerminateProcess(handle, 0)
            except OSError:
                pass

    def __call__(
        self, work: Path, env: dict[str, str], timeout: float
    ) -> tuple[bool, str]:
        return self.run(work, env, timeout)

    # ------------------------------------------------------------------ run
    def run(
        self, work: Path, env: dict[str, str], timeout: float
    ) -> tuple[bool, str]:
        report = GuardReport(exe=str(self.exe))
        self.last = report
        self._cancel.clear()
        started = time.monotonic()
        if os.name != "nt":
            report.reason = "仅支持 Windows"
            return False, report.reason

        patches = game_string_patches(self.exe)
        labels = {patch.label for patch in patches}
        if {"start", "client"} - labels:
            report.reason = (
                "timbre_profile_missing：嵌入式 wuwa 配置里找不到 "
                + ", ".join(sorted({"start", "client"} - labels))
            )
            startup_log.log(f"timbre-guard: {report.reason}", "WARNING")
            return False, report.reason

        k32 = _kernel32()
        self._configure(k32)
        env_block = _environment_block(env)
        startup = STARTUPINFOW()
        startup.cb = ctypes.sizeof(startup)
        startup.dwFlags = 0x1
        startup.wShowWindow = 0
        info = PROCESS_INFORMATION()
        created = k32.CreateProcessW(
            str(self.exe),
            None,
            None,
            None,
            False,
            _CREATE_SUSPENDED | _CREATE_NO_WINDOW | _CREATE_UNICODE_ENVIRONMENT,
            ctypes.byref(env_block),
            str(self.exe.parent),
            ctypes.byref(startup),
            ctypes.byref(info),
        )
        if not created:
            report.reason = f"启动 Timbre 失败：{ctypes.WinError(ctypes.get_last_error())}"
            return False, report.reason
        report.pid = info.dwProcessId
        self._process_handle = info.hProcess

        handle = 0
        stop = threading.Event()
        try:
            handle = _open_process(k32, info.dwProcessId)
            base = _peb_image_base(k32, handle)
            report.image_base = base
            for patch in patches:
                address = base + patch.rva
                current = ctypes.create_string_buffer(len(patch.expected))
                got = ctypes.c_size_t()
                if not k32.ReadProcessMemory(
                    handle,
                    ctypes.c_void_p(address),
                    current,
                    len(patch.expected),
                    ctypes.byref(got),
                ):
                    raise ctypes.WinError(ctypes.get_last_error())
                if current.raw[: len(patch.expected)] != patch.expected:
                    raise OSError(
                        f"{patch.label} 字串与预期不符（偏移 {patch.rva:#x}）"
                    )
                _writable_page(k32, handle, address)
                if not k32.WriteProcessMemory(
                    handle,
                    ctypes.c_void_p(address),
                    patch.replacement,
                    len(patch.replacement),
                    ctypes.byref(got),
                ):
                    raise ctypes.WinError(ctypes.get_last_error())
                report.patched.append(patch.label)

            k32.ResumeThread(info.hThread)
            if self.hide_windows:
                threading.Thread(
                    target=_hide_windows_for,
                    args=(info.dwProcessId, 6.0, stop),
                    name="timbre-guard-hide",
                    daemon=True,
                ).start()
            startup_log.log(
                "timbre-guard: Timbre 已启动 "
                f"pid={info.dwProcessId} base={base:#x} "
                f"patched={report.patched}"
            )
            ok, text = self._wait(k32, info, env, timeout)
            report.ok = ok
            report.log = text[-4000:]
            report.waited_ms = int((time.monotonic() - started) * 1000)
            if not ok and not report.reason:
                last = text.strip().splitlines()[-1] if text.strip() else "无输出"
                report.reason = f"Timbre 没有完成导入（{report.waited_ms} ms）：{last}"
            startup_log.log(f"timbre-guard: {report.summary()}")
            return ok, text
        except OSError as exc:
            report.reason = f"{type(exc).__name__}: {exc}"
            startup_log.log(f"timbre-guard: {report.reason}", "WARNING")
            return False, report.reason
        finally:
            stop.set()
            try:
                if k32.WaitForSingleObject(info.hProcess, 0) != 0:
                    k32.TerminateProcess(info.hProcess, 0)
            except OSError:
                pass
            for closeable in (handle, info.hThread, info.hProcess):
                if closeable:
                    try:
                        k32.CloseHandle(closeable)
                    except OSError:
                        pass
            self._process_handle = 0

    # ------------------------------------------------------------------ parts
    @staticmethod
    def _configure(k32) -> None:
        k32.CreateProcessW.restype = wintypes.BOOL
        k32.CreateProcessW.argtypes = [
            wintypes.LPCWSTR,
            wintypes.LPWSTR,
            wintypes.LPVOID,
            wintypes.LPVOID,
            wintypes.BOOL,
            wintypes.DWORD,
            wintypes.LPVOID,
            wintypes.LPCWSTR,
            ctypes.POINTER(STARTUPINFOW),
            ctypes.POINTER(PROCESS_INFORMATION),
        ]
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k32.ReadProcessMemory.restype = wintypes.BOOL
        k32.ReadProcessMemory.argtypes = [
            wintypes.HANDLE,
            wintypes.LPVOID,
            wintypes.LPVOID,
            ctypes.c_size_t,
            ctypes.POINTER(ctypes.c_size_t),
        ]
        k32.WriteProcessMemory.restype = wintypes.BOOL
        k32.WriteProcessMemory.argtypes = [
            wintypes.HANDLE,
            wintypes.LPVOID,
            wintypes.LPVOID,
            ctypes.c_size_t,
            ctypes.POINTER(ctypes.c_size_t),
        ]
        k32.VirtualProtectEx.restype = wintypes.BOOL
        k32.VirtualProtectEx.argtypes = [
            wintypes.HANDLE,
            wintypes.LPVOID,
            ctypes.c_size_t,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
        ]
        k32.ResumeThread.restype = wintypes.DWORD
        k32.ResumeThread.argtypes = [wintypes.HANDLE]
        k32.WaitForSingleObject.restype = wintypes.DWORD
        k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        k32.TerminateProcess.restype = wintypes.BOOL
        k32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
        k32.CloseHandle.restype = wintypes.BOOL
        k32.CloseHandle.argtypes = [wintypes.HANDLE]

    def _wait(
        self,
        k32,
        info: PROCESS_INFORMATION,
        env: dict[str, str],
        timeout: float,
    ) -> tuple[bool, str]:
        log = Path(env.get("LOCALAPPDATA", "")) / "Overtone" / "timbre.log"
        started = time.monotonic()
        text = ""
        saw_intake = False
        last_change = started
        exited_at: float | None = None
        while time.monotonic() - started < timeout:
            if self._cancel.is_set():
                return False, text
            time.sleep(0.3)
            try:
                if log.is_file():
                    latest = log.read_text(encoding="utf-8", errors="replace")
                    if latest != text:
                        text = latest
                        last_change = time.monotonic()
            except OSError:
                pass
            now = time.monotonic()
            if "intake" in text:
                saw_intake = True
            if "the game is running" in text:
                return False, text
            if saw_intake and _INTAKE_DONE.search(text):
                return True, text
            if k32.WaitForSingleObject(info.hProcess, 0) == 0:
                if exited_at is None:
                    exited_at = now
                if now - last_change > 5.0:
                    return bool(_INTAKE_DONE.search(text)), text
        return bool(saw_intake and _INTAKE_DONE.search(text)), text
