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

A second gate sits after Timbre locates the install and before the intake
proper starts: a virtual "is the game running" call whose bool result becomes
``Not taken: <path>: the game is running. Close it first.``  Hooking the scan
helper is not enough for it once the game's window and renderer are up.  The
call site (``call qword ptr [rax+0x28]`` at ``timbre.exe+0x1E84750``) is
rewritten to ``xor eax, eax ; nop`` in the suspended child, so the detector
never runs and the intake proceeds.  The result is used only for that error
branch, so skipping it changes nothing else.
"""

from __future__ import annotations

import ctypes
import json
import os
import re
import struct
import subprocess
import sys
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
_PAGE_EXECUTE_READWRITE = 0x40

# The two profile lines the game check reads.  The value between the quotes is
# replaced in the suspended child.
_GAME_LINES = (
    b'start = "Wuthering Waves.exe"',
    b'client = "Client/Binaries/Win64/Client-Win64-Shipping.exe"',
)
# mov eax, 4 ; ret   -- EAI_FAIL for getaddrinfo, an invalid Toolhelp handle
_STUB = b"\xB8\x04\x00\x00\x00\xC3"
# Timbre 26.1224.0 process-scan helper: returns whether a process matches the
# current predicate.  Forcing it false is what actually lets intake run while
# the game is up; the embedded profile names alone do not.
_SCAN_RESULT_RVA = 0xD20A22
_SCAN_RESULT_EXPECTED = bytes([0x44, 0x89, 0xE8])  # mov eax, r13d
_SCAN_RESULT_PATCH = bytes([0x31, 0xC0, 0x90])     # xor eax, eax ; nop
_SCAN_ENTRY_RVA = 0xD2089A
_SCAN_ENTRY_EXPECTED = bytes([0x55, 0x41, 0x57, 0x41])
# Timbre 26.1224.0 in-world gate: `call qword ptr [rax+0x28]` asks the game
# detector whether the game holds the install.  Its result feeds only the
# "Not taken: ... the game is running. Close it first." error, so replacing
# the call with `xor eax, eax ; nop` both skips the detector (which can block
# or crash in-world) and makes the gate answer "not running".
_GATE_CALL_RVA = 0x1EAC260
_GATE_CALL_EXPECTED = bytes([0xFF, 0x50, 0x28])  # call qword ptr [rax+0x28]
_GATE_CALL_PATCH = bytes([0x31, 0xC0, 0x90])    # xor eax, eax ; nop

# Frida hook used while the game runs: the native runtime's process-scan
# helper (timbre.exe+0xD2089A) must report "no match", the in-world gate call
# must be skipped, and DNS must fail fast so the release/roster check cannot
# stall the intake.  The game window is minimized around the run (see
# game_window).
_FRIDA_JS = r"""
(function () {
  var scan = false;
  var gate = false;
  try {
    var m = Process.getModuleByName('timbre.exe');
    var p = new Uint8Array(m.base.add(0xD2089A).readByteArray(4));
    if (p[0] === 0x55 && p[1] === 0x41 && p[2] === 0x57) {
      Interceptor.attach(m.base.add(0xD2089A), {
        onLeave: function (rv) { rv.replace(0); }
      });
      scan = true;
    }
  } catch (e) {}
  try {
    var m2 = Process.getModuleByName('timbre.exe');
    var g = m2.base.add(0x1EAC260);
    var b = new Uint8Array(g.readByteArray(3));
    if (b[0] === 0xFF && b[1] === 0x50 && b[2] === 0x28) {
      var page = g.and(ptr('0xFFFFFFFFFFFFF000'));
      Memory.protect(page, 0x1000, 'rwx');
      g.writeByteArray([0x31, 0xC0, 0x90]);
      Memory.protect(page, 0x1000, 'r-x');
      var after = new Uint8Array(g.readByteArray(3));
      gate = after[0] === 0x31 && after[1] === 0xC0 && after[2] === 0x90;
    }
  } catch (e) {}
  try {
    var ga = Process.getModuleByName('ws2_32.dll').getExportByName('getaddrinfo');
    if (ga) {
      Interceptor.replace(ga, new NativeCallback(function () { return 4; },
        'int', ['pointer', 'pointer', 'pointer', 'pointer']));
    }
  } catch (e) {}
  send({ ready: true, scan: scan, gate: gate });
})();
"""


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
    dns_slot: int = 0
    dns_patches: int = 0
    extra_stubs: list[tuple[int, int]] = field(default_factory=list)
    scan_patched: bool = False
    gate_patched: bool = False
    cdp_written: int = 0
    cdp_already: int = 0
    cdp_value: dict = field(default_factory=dict)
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


def _rva_to_offset(
    rva: int, sections: list[tuple[str, int, int, int, int]]
) -> int | None:
    for _name, va, _vsize, raw, rsize in sections:
        if va <= rva < va + rsize:
            return raw + (rva - va)
    return None


def iat_rva(exe: Path, dll_name: str, function: str) -> int | None:
    """IAT slot of ``dll_name!function`` in *exe*, or ``None``."""
    try:
        data = exe.read_bytes()
    except OSError:
        return None
    try:
        pe, sections = _sections(data)
        opt = pe + 24
        magic = struct.unpack_from("<H", data, opt)[0]
        directories = opt + (112 if magic == 0x20B else 96)
        import_rva, import_size = struct.unpack_from("<II", data, directories + 8)
        offset = _rva_to_offset(import_rva, sections)
        if offset is None:
            return None
        target = dll_name.lower()
        while True:
            ilt, _stamp, _forward, name_rva, iat = struct.unpack_from(
                "<IIIII", data, offset
            )
            if not name_rva:
                return None
            name_offset = _rva_to_offset(name_rva, sections)
            if name_offset is None:
                return None
            end = data.index(b"\0", name_offset)
            dll = data[name_offset:end].decode(errors="replace").lower()
            if dll == target:
                thunk_offset = _rva_to_offset(ilt or iat, sections)
                if thunk_offset is None:
                    return None
                index = 0
                while True:
                    value = struct.unpack_from(
                        "<Q", data, thunk_offset + index * 8
                    )[0]
                    if value == 0:
                        break
                    if not value >> 63:
                        entry = _rva_to_offset((value & 0x7FFFFFFF) + 2, sections)
                        if entry is not None:
                            stop = data.index(b"\0", entry)
                            name = data[entry:stop].decode(errors="replace")
                            if name == function:
                                return iat + index * 8
                    index += 1
                return None
            offset += 20
    except (ValueError, struct.error, IndexError):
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


def _read_u64(k32, handle: int, address: int) -> int:
    value = ctypes.c_uint64()
    got = ctypes.c_size_t()
    if not k32.ReadProcessMemory(
        handle, ctypes.c_void_p(address), ctypes.byref(value), 8, ctypes.byref(got)
    ):
        raise ctypes.WinError(ctypes.get_last_error())
    return value.value


def _write_u64(k32, handle: int, address: int, value: int) -> None:
    _writable_page(k32, handle, address)
    payload = ctypes.c_uint64(value)
    got = ctypes.c_size_t()
    if not k32.WriteProcessMemory(
        handle, ctypes.c_void_p(address), ctypes.byref(payload), 8, ctypes.byref(got)
    ):
        raise ctypes.WinError(ctypes.get_last_error())


def _enforce_iat(k32, handle: int, address: int, stub: int, stop, counter) -> None:
    """Keep one IAT slot pointed at *stub* once the loader resolves it."""
    while not stop.is_set():
        try:
            value = _read_u64(k32, handle, address)
            if value >= 0x10000 and value != stub:
                _write_u64(k32, handle, address, stub)
                counter[0] += 1
        except OSError:
            pass
        stop.wait(0.002)


def _writable_page(k32, handle: int, address: int) -> None:
    old = wintypes.DWORD()
    page = address & ~0xFFF
    if not k32.VirtualProtectEx(
        handle, ctypes.c_void_p(page), 0x2000, _PAGE_READWRITE, ctypes.byref(old)
    ):
        raise ctypes.WinError(ctypes.get_last_error())


def _writable_code_page(k32, handle: int, address: int) -> None:
    """Make one code page writable *and executable* for an instruction patch."""
    old = wintypes.DWORD()
    page = address & ~0xFFF
    if not k32.VirtualProtectEx(
        handle,
        ctypes.c_void_p(page),
        0x2000,
        _PAGE_EXECUTE_READWRITE,
        ctypes.byref(old),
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


def _frida_module():
    try:
        import frida  # noqa: F401

        return frida
    except Exception:
        return None


def _is_elevated() -> bool:
    """True when this process runs with an elevated token."""
    if os.name != "nt":
        return False
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def _launcher_command() -> list[str]:
    """Command that starts a medium copy of this launcher."""
    argv0 = Path(sys.argv[0])
    try:
        is_exe = (
            argv0.is_file()
            and argv0.suffix.lower() == ".exe"
            and "python" not in argv0.name.lower()
        )
    except OSError:
        is_exe = False
    if is_exe:
        standard = argv0.parent / "WuWaLauncher-Standard.exe"
        if standard.is_file():
            # The Standard build has no requireAdministrator manifest, so the
            # medium token keeps it medium.
            return [str(standard)]
        return [str(argv0)]
    root = Path(__file__).resolve().parents[3]
    run_py = root / "run.py"
    if run_py.is_file():
        return [sys.executable, str(run_py)]
    return [sys.executable, "-m", "wuwa_dx12_launcher"]


def _has_scan_helper(exe: Path) -> bool:
    """True when the file carries Timbre's process-scan helper prologue."""
    try:
        data = exe.read_bytes()
        _pe, sections = _sections(data)
        offset = _rva_to_offset(_SCAN_ENTRY_RVA, sections)
        if offset is None:
            return False
        return (
            data[offset : offset + len(_SCAN_ENTRY_EXPECTED)]
            == _SCAN_ENTRY_EXPECTED
        )
    except (OSError, ValueError, struct.error, IndexError):
        return False


def _has_gate_call(exe: Path) -> bool:
    """True when the file carries the in-world gate call site."""
    try:
        data = exe.read_bytes()
        _pe, sections = _sections(data)
        offset = _rva_to_offset(_GATE_CALL_RVA, sections)
        if offset is None:
            return False
        return (
            data[offset : offset + len(_GATE_CALL_EXPECTED)]
            == _GATE_CALL_EXPECTED
        )
    except (OSError, ValueError, struct.error, IndexError):
        return False


# --------------------------------------------------------------------------- runner
class TimbreGuardRunner:
    """``shadow_intake`` runner that starts Timbre with its game names hidden."""

    def __init__(
        self,
        exe: Path | str,
        *,
        hide_windows: bool = True,
        extra_stubs: dict[tuple[str, str], int] | None = None,
        visible: bool = False,
        game_pid: int = 0,
        hide_game: bool = True,
    ) -> None:
        self.exe = Path(exe)
        self.game_pid = int(game_pid or 0)
        self.hide_windows = hide_windows
        # Hiding the game with SW_HIDE is the old workaround for WebView2's
        # occlusion.  It makes the taskbar icon vanish and reappear; the
        # medium-integrity worker no longer needs it, so the bridge starts
        # with it off and flips it on only if a describe really fails.
        self.hide_game = bool(hide_game)
        # Experimental: show the Tauri window (WebView2 may not initialise its
        # frontend while it is created hidden under a running game).
        self.visible = visible
        # Experimental: (dll, function) -> value returned by a tiny stub.
        # Used to probe which session check keeps intake from starting.
        self.extra_stubs = dict(extra_stubs or {})
        self.last = GuardReport(exe=str(self.exe))
        self._cancel = threading.Event()
        self._process_handle = 0
        # Stage library handed to __call__; the CDP path checks it for
        # overtone.mod.toml while a racing automatic intake settles.
        self.stage: Path | None = None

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
        try:
            self.stage = Path(work)
        except (TypeError, ValueError):
            self.stage = None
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
        try:
            self.stage = Path(work)
        except (TypeError, ValueError):
            self.stage = None
        if _is_elevated():
            # WebView2 refuses to run elevated; delegate to a medium copy.
            return self._run_delegated(work, env, timeout, report)

        # Preferred path: Frida spawns Timbre, forces the native runtime's
        # process-scan helper to report "no match", and fails DNS fast.  The
        # in-memory instruction patch is kept only as a fallback for builds
        # without Frida; it is not equivalent and can exit early.
        if _frida_module() is not None and _has_scan_helper(self.exe):
            return self._run_frida(env, timeout, report)

        patches = game_string_patches(self.exe)
        labels = {patch.label for patch in patches}
        string_ready = not ({"start", "client"} - labels)
        if not _has_scan_helper(self.exe) and not string_ready:
            report.reason = (
                "timbre_profile_missing：嵌入式 wuwa 配置里找不到 "
                + ", ".join(sorted({"start", "client"} - labels))
            )
            startup_log.log(f"timbre-guard: {report.reason}", "WARNING")
            return False, report.reason

        # The release check runs before intake and can sit on a slow GitHub
        # route for minutes.  Failing getaddrinfo turns that into the same
        # immediate "release index could not be fetched" warning an offline
        # machine gets, and intake continues.  The slot is unresolved while
        # suspended, so it is enforced from a thread after ResumeThread.
        dns_slot = iat_rva(self.exe, "ws2_32.dll", "getaddrinfo")
        report.dns_slot = dns_slot or 0
        extra_slots: list[tuple[int, int]] = []
        for (dll, function), value in self.extra_stubs.items():
            slot = iat_rva(self.exe, dll, function)
            if slot:
                extra_slots.append((slot, value))
        report.extra_stubs = extra_slots

        k32 = _kernel32()
        self._configure(k32)
        env_block = _environment_block(env)
        startup = STARTUPINFOW()
        startup.cb = ctypes.sizeof(startup)
        startup.dwFlags = 0x1
        startup.wShowWindow = 1 if self.visible else 0
        info = PROCESS_INFORMATION()
        flags = _CREATE_SUSPENDED | _CREATE_UNICODE_ENVIRONMENT
        if not self.visible:
            flags |= _CREATE_NO_WINDOW
        created = k32.CreateProcessW(
            str(self.exe),
            None,
            None,
            None,
            False,
            flags,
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
            # The embedded profile names alone do not stop the game check:
            # the process-scan helper still matches the live game.  Replace
            # its entry with `xor eax, eax ; ret` so every caller sees "no
            # matching process".  Fall back to the name patches only when the
            # helper's prologue does not match this Timbre build.
            scan_ok = False
            scan_address = base + _SCAN_RESULT_RVA
            probe = ctypes.create_string_buffer(len(_SCAN_RESULT_EXPECTED))
            got_probe = ctypes.c_size_t()
            if k32.ReadProcessMemory(
                handle,
                ctypes.c_void_p(scan_address),
                probe,
                len(_SCAN_RESULT_EXPECTED),
                ctypes.byref(got_probe),
            ) and probe.raw[: len(_SCAN_RESULT_EXPECTED)] == _SCAN_RESULT_EXPECTED:
                _writable_code_page(k32, handle, scan_address)
                if k32.WriteProcessMemory(
                    handle,
                    ctypes.c_void_p(scan_address),
                    _SCAN_RESULT_PATCH,
                    len(_SCAN_RESULT_PATCH),
                    ctypes.byref(got_probe),
                ):
                    report.scan_patched = True
                    scan_ok = True
            startup_log.log(
                f"timbre-guard: scan_patch={scan_ok} rva={_SCAN_RESULT_RVA:#x}"
            )
            # The detector call after "found its install" is skipped outright:
            # in-world it answers true (or blocks), and its bool is only used
            # for the "Not taken: ... game is running" error branch.
            gate_ok = False
            gate_address = base + _GATE_CALL_RVA
            gate_probe = ctypes.create_string_buffer(len(_GATE_CALL_EXPECTED))
            got_gate = ctypes.c_size_t()
            if k32.ReadProcessMemory(
                handle,
                ctypes.c_void_p(gate_address),
                gate_probe,
                len(_GATE_CALL_EXPECTED),
                ctypes.byref(got_gate),
            ) and (
                gate_probe.raw[: len(_GATE_CALL_EXPECTED)]
                == _GATE_CALL_EXPECTED
            ):
                _writable_code_page(k32, handle, gate_address)
                if k32.WriteProcessMemory(
                    handle,
                    ctypes.c_void_p(gate_address),
                    _GATE_CALL_PATCH,
                    len(_GATE_CALL_PATCH),
                    ctypes.byref(got_gate),
                ):
                    gate_ok = True
            report.gate_patched = gate_ok
            startup_log.log(
                f"timbre-guard: gate_patch={gate_ok} rva={_GATE_CALL_RVA:#x}"
            )
            if not scan_ok and not string_ready:
                raise OSError(
                    "timbre_profile_missing：嵌入式 wuwa 配置里找不到 "
                    + ", ".join(sorted({"start", "client"} - labels))
                )
            for patch in ([] if scan_ok else patches):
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
            if self.hide_windows and not self.visible:
                threading.Thread(
                    target=_hide_windows_for,
                    args=(info.dwProcessId, 6.0, stop),
                    name="timbre-guard-hide",
                    daemon=True,
                ).start()
            dns_counter = [0]
            if dns_slot or extra_slots:
                stub_page = k32.VirtualAllocEx(
                    handle, None, 0x1000, 0x3000, 0x40
                )
                if stub_page:
                    written = ctypes.c_size_t()
                    if dns_slot:
                        k32.WriteProcessMemory(
                            handle,
                            ctypes.c_void_p(stub_page),
                            _STUB,
                            len(_STUB),
                            ctypes.byref(written),
                        )
                        threading.Thread(
                            target=_enforce_iat,
                            args=(k32, handle, base + dns_slot, int(stub_page), stop, dns_counter),
                            name="timbre-guard-dns",
                            daemon=True,
                        ).start()
                    for index, (slot, value) in enumerate(extra_slots, start=1):
                        code = b"\xB8" + struct.pack("<I", value & 0xFFFFFFFF) + b"\xC3"
                        address = int(stub_page) + index * 16
                        k32.WriteProcessMemory(
                            handle,
                            ctypes.c_void_p(address),
                            code,
                            len(code),
                            ctypes.byref(written),
                        )
                        threading.Thread(
                            target=_enforce_iat,
                            args=(k32, handle, base + slot, address, stop, dns_counter),
                            name="timbre-guard-extra",
                            daemon=True,
                        ).start()
            startup_log.log(
                "timbre-guard: Timbre 已启动 "
                f"pid={info.dwProcessId} base={base:#x} "
                f"patched={report.patched} dns_slot={dns_slot and hex(dns_slot)}"
            )
            ok, text = self._wait(k32, info, env, timeout)
            report.dns_patches = dns_counter[0]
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
        k32.VirtualAllocEx.restype = ctypes.c_void_p
        k32.VirtualAllocEx.argtypes = [
            wintypes.HANDLE,
            wintypes.LPVOID,
            ctypes.c_size_t,
            wintypes.DWORD,
            wintypes.DWORD,
        ]
        k32.ResumeThread.restype = wintypes.DWORD
        k32.ResumeThread.argtypes = [wintypes.HANDLE]
        k32.WaitForSingleObject.restype = wintypes.DWORD
        k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        k32.TerminateProcess.restype = wintypes.BOOL
        k32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
        k32.CloseHandle.restype = wintypes.BOOL
        k32.CloseHandle.argtypes = [wintypes.HANDLE]

    def _run_frida(self, env, timeout, report):
        frida = _frida_module()
        if frida is None:
            report.reason = "Frida 不可用"
            return False, report.reason
        from .game_window import (
            find_game_window,
            hide_game_window,
            keep_hidden,
            minimize_game_window,
            restore_game_window,
            show_game_window,
            window_visible,
        )

        hwnd = None
        hidden = False
        stop_min = threading.Event()
        if self.game_pid and self.hide_game:
            hwnd = hide_game_window(self.game_pid)
            hidden = hwnd is not None and not window_visible(hwnd)
            if hidden:
                startup_log.log(
                    f"timbre-guard: 游戏窗口隐藏 pid={self.game_pid} hwnd={hwnd}"
                )
            else:
                # A non-elevated bridge cannot hide the elevated game; a
                # minimized window is still visible and usually not enough.
                hwnd = minimize_game_window(self.game_pid) or hwnd
                startup_log.log(
                    "timbre-guard: 隐藏游戏窗口失败，回退最小化 "
                    f"pid={self.game_pid} hwnd={hwnd}",
                    "WARNING",
                )

            # The game restores its own window as soon as it loads or is
            # focused; one ShowWindow is not enough.  Keep it hidden until
            # the intake finishes, then show and restore it.
            def _keep_hidden():
                while not stop_min.is_set():
                    try:
                        if hidden:
                            keep_hidden(hwnd)
                        else:
                            minimize_game_window(self.game_pid)
                    except Exception:
                        pass
                    stop_min.wait(0.4)

            threading.Thread(
                target=_keep_hidden, name="timbre-guard-min", daemon=True
            ).start()
        device = frida.get_local_device()
        pid = 0
        session = None
        window_guard = None
        started = time.monotonic()
        from .timbre_cdp import describe_library, free_port
        from .timbre_window import TimbreWindowGuard

        port = free_port()
        child_env = dict(env)
        existing = child_env.get("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS", "")
        child_env["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"] = (
            f"{existing} --remote-debugging-port={port} "
            "--disable-background-timer-throttling "
            "--disable-renderer-backgrounding "
            "--disable-backgrounding-occluded-windows"
        ).strip()
        from .timbre_window import isolated_webview_folder

        child_env["WEBVIEW2_USER_DATA_FOLDER"] = str(
            isolated_webview_folder(
                child_env.get("LOCALAPPDATA"), "timbre-guard-webview"
            )
        )
        try:
            pid = device.spawn(
                [str(self.exe)],
                cwd=str(self.exe.parent),
                envp=child_env,
            )
            report.pid = pid
            session = device.attach(pid)
            script = session.create_script(_FRIDA_JS)
            messages = []
            script.on("message", lambda message, data: messages.append(message))
            script.load()
            scan_flag = None
            gate_flag = None
            for message in messages:
                payload = message.get("payload") if isinstance(message, dict) else None
                if isinstance(payload, dict) and payload.get("ready"):
                    scan_flag = payload.get("scan")
                    gate_flag = payload.get("gate")
            report.scan_patched = bool(scan_flag)
            report.gate_patched = bool(gate_flag)
            startup_log.log(
                f"timbre-guard: Frida ready scan={scan_flag} gate={gate_flag} "
                f"cdp_port={port} pid={pid}"
            )
            device.resume(pid)
            # Frida spawns without a window hint, and Timbre creates its main
            # window once WebView2 is up.  Hide it for the whole describe.
            window_guard = TimbreWindowGuard(pid).start()
            # The automatic intake stops once the renderer is live.  The same
            # backend still answers its own describe_library command, so drive
            # that over the DevTools port instead of waiting on the log.
            cdp_deadline = time.monotonic() + (
                min(timeout, 240.0) if self.game_pid else timeout
            )
            cdp_value: dict | None = None
            for _attempt in range(3):
                remaining = cdp_deadline - time.monotonic()
                if remaining <= 0:
                    break
                try:
                    cdp = describe_library(port, timeout=remaining)
                except Exception as exc:  # CDP is best effort; log and stop
                    startup_log.log(
                        "timbre-guard: CDP describe 异常 "
                        f"{type(exc).__name__}: {exc}",
                        "WARNING",
                    )
                    cdp = None
                if (
                    cdp is None
                    or not cdp.get("ok")
                    or not isinstance(cdp.get("v"), dict)
                ):
                    break
                cdp_value = cdp["v"]
                report.cdp_value = cdp_value
                report.cdp_written = int(cdp_value.get("written") or 0)
                report.cdp_already = int(cdp_value.get("already") or 0)
                startup_log.log(
                    "timbre-guard: CDP describe "
                    f"written={report.cdp_written} already={report.cdp_already} "
                    f"refused={cdp_value.get('refused')!r} pid={pid}"
                )
                # The startup intake can still be mid-write and answer "busy";
                # let it settle and watch the stage for the file the copy-back
                # needs before asking again.
                settle = min(
                    time.monotonic() + (10.0 if self.game_pid else 5.0),
                    cdp_deadline,
                )
                while time.monotonic() < settle:
                    if self._stage_tomls():
                        break
                    text = self._read_frida_log(env)
                    if _INTAKE_DONE.search(text):
                        break
                    time.sleep(0.3)
                if (
                    self._stage_tomls()
                    or report.cdp_written
                    or report.cdp_already
                ):
                    break
            text = self._read_frida_log(env)
            if cdp_value is not None:
                report.log = text[-4000:]
                report.waited_ms = int((time.monotonic() - started) * 1000)
                if (
                    report.cdp_written
                    or report.cdp_already
                    or self._stage_tomls()
                    or _INTAKE_DONE.search(text)
                ):
                    report.ok = True
                    startup_log.log(
                        f"timbre-guard: Frida {report.summary()} pid={pid}"
                    )
                    return True, text
                report.reason = (
                    "Timbre 没有生成 overtone.mod.toml（CDP describe 返回 0）"
                )
                startup_log.log(f"timbre-guard: {report.reason}", "WARNING")
                return False, text
            startup_log.log(
                "timbre-guard: CDP describe 不可用，回退到日志等待",
                "WARNING",
            )
            # A minimized game must not stay hidden forever if the intake
            # wedges; give it a bounded window.
            effective_timeout = min(timeout, 45.0) if self.game_pid else timeout
            ok, text = self._wait_frida(pid, env, effective_timeout)
            report.ok = ok
            report.log = text[-4000:]
            report.waited_ms = int((time.monotonic() - started) * 1000)
            if not ok and not report.reason:
                last = text.strip().splitlines()[-1] if text.strip() else "无输出"
                report.reason = f"Timbre 没有完成导入（{report.waited_ms} ms）：{last}"
            startup_log.log(f"timbre-guard: Frida {report.summary()} pid={pid}")
            return ok, text
        except Exception as exc:
            report.reason = f"Frida 失败：{type(exc).__name__}: {exc}"
            startup_log.log(f"timbre-guard: {report.reason}", "WARNING")
            return False, report.reason
        finally:
            stop_min.set()
            if session is not None:
                try:
                    session.detach()
                except Exception:
                    pass
            if pid:
                try:
                    device.kill(pid)
                except Exception:
                    pass
            if window_guard is not None:
                window_guard.stop()
            if self.game_pid and self.hide_game:
                if hidden:
                    show_game_window(hwnd)
                else:
                    restore_game_window(find_game_window(self.game_pid) or hwnd)
            elif not self.game_pid:
                restore_game_window(hwnd)

    def _run_delegated(self, work, env, timeout, report):
        """Hide the game here, run Timbre in a medium-integrity worker."""
        from .game_window import (
            find_game_window,
            hide_game_window,
            keep_hidden,
            restore_game_window,
            show_game_window,
            window_visible,
        )
        from .medium_process import spawn_medium

        hwnd = None
        hidden = False
        stop_hide = threading.Event()
        if self.game_pid and self.hide_game:
            hwnd = hide_game_window(self.game_pid)
            hidden = hwnd is not None and not window_visible(hwnd)
            startup_log.log(
                "timbre-guard: 游戏窗口"
                + ("隐藏" if hidden else "隐藏失败")
                + f" pid={self.game_pid} hwnd={hwnd}",
                "INFO" if hidden else "WARNING",
            )

            def _keep_hidden():
                while not stop_hide.is_set():
                    try:
                        keep_hidden(hwnd)
                    except Exception:
                        pass
                    stop_hide.wait(0.4)

            threading.Thread(
                target=_keep_hidden, name="timbre-guard-hide", daemon=True
            ).start()

        stage = Path(work)
        base = stage.parent if stage.parent.is_dir() else Path(
            os.environ.get("TEMP", ".")
        )
        token = str(os.getpid())
        request = base / f"timbre-worker-{token}.json"
        result_path = base / f"timbre-worker-{token}.result.json"
        command = subprocess.list2cmdline(
            [*_launcher_command(), "--timbre-worker", str(request)]
        )
        try:
            # The elevated bridge creates the stage with a high integrity
            # label; the medium worker (and Timbre) cannot write into it.
            # Relabel the throw-away stage tree as medium first.  Hardlinks
            # mean the live Mod files get the same (normal) label.
            try:
                domain = os.environ.get("USERDOMAIN", "").strip()
                user = os.environ.get("USERNAME", "").strip()
                account = f"{domain}\\{user}" if domain and user else user
                if account:
                    commands = [
                        [
                            "icacls",
                            str(stage),
                            "/grant:r",
                            f"{account}:(OI)(CI)F",
                            "/T",
                            "/C",
                            "/Q",
                        ],
                        [
                            "icacls",
                            str(stage),
                            "/setintegritylevel",
                            "(OI)(CI)M",
                            "/T",
                            "/C",
                            "/Q",
                        ],
                    ]
                    for relabel_command in commands:
                        try:
                            relabel = subprocess.run(
                                relabel_command,
                                capture_output=True,
                                timeout=60,
                                creationflags=getattr(
                                    subprocess, "CREATE_NO_WINDOW", 0
                                ),
                            )
                            startup_log.log(
                                "timbre-guard: 影子库权限 "
                                f"step={relabel_command[2]} rc={relabel.returncode}"
                            )
                            if relabel.returncode != 0:
                                startup_log.log(
                                    "timbre-guard: 放宽影子库失败 "
                                    f"code={relabel.returncode} "
                                    f"{relabel.stderr[-200:]!r}",
                                    "WARNING",
                                )
                        except Exception as exc:
                            startup_log.log(
                                f"timbre-guard: 放宽影子库异常：{exc}",
                                "WARNING",
                            )
            except Exception as exc:
                startup_log.log(
                    f"timbre-guard: 放宽影子库异常：{exc}", "WARNING"
                )
            request.write_text(
                json.dumps(
                    {
                        "exe": str(self.exe),
                        "work": str(stage),
                        "env": env,
                        "timeout": float(timeout),
                        "result": str(result_path),
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            started, code, error = spawn_medium(
                command,
                cwd=Path(sys.argv[0]).resolve().parent,
                env=dict(os.environ),
                timeout=float(timeout) + 30.0,
            )
            if not started or not result_path.is_file():
                raise OSError(error or f"worker 没有写结果（exit={code}）")
            data = json.loads(result_path.read_text(encoding="utf-8"))
            report.ok = bool(data.get("ok"))
            report.reason = str(data.get("reason") or "")
            report.log = str(data.get("text") or "")[-4000:]
            report.waited_ms = int(data.get("waited_ms") or 0)
            report.cdp_written = int(data.get("cdp_written") or 0)
            report.cdp_already = int(data.get("cdp_already") or 0)
            report.gate_patched = bool(data.get("gate"))
            report.scan_patched = bool(data.get("scan"))
            startup_log.log(
                "timbre-guard: 非提权 worker "
                f"{report.summary()} cdp={report.cdp_written}/"
                f"{report.cdp_already} exit={code}"
            )
            return report.ok, report.log
        except Exception as exc:
            startup_log.log(
                "timbre-guard: 非提权 worker 失败："
                f"{type(exc).__name__}: {exc!r}",
                "WARNING",
            )
            # The in-process path still handles the game-closed case; WebView2
            # is unavailable while this process is elevated.
            return self._run_frida(env, timeout, report)
        finally:
            stop_hide.set()
            for path in (request, result_path):
                try:
                    path.unlink()
                except OSError:
                    pass
            if self.game_pid and self.hide_game:
                if hidden:
                    show_game_window(hwnd)
                else:
                    restore_game_window(
                        find_game_window(self.game_pid) or hwnd
                    )

    @staticmethod
    def _read_frida_log(env: dict[str, str]) -> str:
        log = Path(env.get("LOCALAPPDATA", "")) / "Overtone" / "timbre.log"
        try:
            return log.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""

    def _stage_tomls(self) -> int:
        """Count the descriptions a running intake has already written."""
        stage = self.stage
        if stage is None:
            return 0
        try:
            return sum(1 for _ in stage.rglob("overtone.mod.toml"))
        except OSError:
            return 0

    def _wait_frida(self, pid: int, env: dict[str, str], timeout: float):
        import psutil

        log = Path(env.get("LOCALAPPDATA", "")) / "Overtone" / "timbre.log"
        started = time.monotonic()
        text = ""
        saw_intake = False
        while time.monotonic() - started < timeout:
            if self._cancel.is_set():
                return False, text
            time.sleep(0.3)
            try:
                if log.is_file():
                    text = log.read_text(encoding="utf-8", errors="replace")
            except OSError:
                pass
            if "intake" in text:
                saw_intake = True
            if "the game is running" in text:
                return False, text
            if saw_intake and _INTAKE_DONE.search(text):
                return True, text
            try:
                if not psutil.pid_exists(pid):
                    time.sleep(0.5)
                    try:
                        text = log.read_text(encoding="utf-8", errors="replace")
                    except OSError:
                        pass
                    return bool(_INTAKE_DONE.search(text)), text
            except Exception:
                pass
        return bool(saw_intake and _INTAKE_DONE.search(text)), text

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
