"""Let 3DMigoto win the swap-chain race against driver frame generation.

The DX11 chain injects ``WWMI\\d3d11.dll`` (3DMigoto) and the ReShade extra
library.  ``d3dx.ini`` ships ``dll_initialization_delay = 500`` because the
game needs ~50 ms and co-injecting ReShade needs ~150 ms.  That half second is
also the window in which a driver-side frame generator (NVIDIA Smooth Motion /
the frame-generation overlay) can create its own hidden device and swap chain
first: 3DMigoto then sees ``Unexpected call back into
IDXGIFactory2::CreateSwapChainForHwnd`` and never owns the game's swap chain,
so the overlay text and the mods never initialise.

Lowering the delay to the documented ReShade minimum (150 ms) keeps the game
from crashing while letting 3DMigoto install its hooks before the driver
overlay does.  The original values are written next to the file and restored on
every switch back, so this is reversible and idempotent.
"""

from __future__ import annotations

import json
import re
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import startup_log

# 150 ms is the value the bundled d3dx.ini documents as required for
# co-injecting ReShade; anything lower risks the 2.4+ startup crash.
DEFAULT_DELAY_MS = 150
BACKUP_SUFFIX = ".before-coexist"
_SECTION_RE = re.compile(r"^\s*\[([^\]]+)\]\s*$")


@dataclass
class CoexistReport:
    changed: list[str] = field(default_factory=list)
    restored: list[str] = field(default_factory=list)
    delay: int = DEFAULT_DELAY_MS


def _read_text(path: Path) -> tuple[str, bool]:
    raw = path.read_bytes()
    bom = raw.startswith(b"\xef\xbb\xbf")
    return raw.decode("utf-8-sig", errors="replace"), bom


def _write_text(path: Path, text: str, bom: bool) -> None:
    data = text.encode("utf-8")
    if bom:
        data = b"\xef\xbb\xbf" + data
    path.write_bytes(data)


def _set_ini_value(text: str, section: str, key: str, value: str) -> tuple[str, bool]:
    """Set ``key`` in ``section``; returns (text, changed)."""
    lines = text.splitlines(keepends=True)
    newline = "\r\n" if "\r\n" in text else "\n"
    current_section = None
    for index, line in enumerate(lines):
        body = line.rstrip("\r\n")
        match = _SECTION_RE.match(body)
        if match:
            current_section = match.group(1).strip().lower()
            continue
        if current_section != section.lower():
            continue
        if "=" not in body:
            continue
        existing_key, existing_value = body.split("=", 1)
        if existing_key.strip() != key:
            continue
        if existing_value.strip() == value:
            return text, False
        ending = line[len(body):]
        lines[index] = f"{key} = {value}{ending or newline}"
        return "".join(lines), True
    return text, False


def _backup(path: Path) -> Path:
    backup = path.with_name(path.name + BACKUP_SUFFIX)
    if not backup.exists():
        backup.write_bytes(path.read_bytes())
    return backup


def apply_low_latency_hooks(
    wwmi_dir: Path | str,
    delay_ms: int = DEFAULT_DELAY_MS,
) -> CoexistReport:
    """Lower the 3DMigoto init delay and XXMI's inject delay."""
    report = CoexistReport(delay=delay_ms)
    wwmi = Path(wwmi_dir)
    value = str(int(delay_ms))

    d3dx = wwmi / "d3dx.ini"
    if d3dx.is_file():
        text, bom = _read_text(d3dx)
        # 3DMigoto reads the key from [System]; older trees keep it under
        # [Include], so try both instead of assuming one section name.
        updated, changed = text, False
        for section in ("System", "Include"):
            updated, changed = _set_ini_value(updated, section, "dll_initialization_delay", value)
            if changed:
                break
        if changed:
            _backup(d3dx)
            _write_text(d3dx, updated, bom)
            report.changed.append(f"{d3dx.name}: dll_initialization_delay={value}")

    config = wwmi.parent / "XXMI Launcher Config.json"
    if config.is_file():
        try:
            data = json.loads(config.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError) as exc:
            startup_log.log(f"coexist: 读取 XXMI 配置失败: {exc}", "WARNING")
            data = None
        if isinstance(data, dict):
            importer = (
                data.setdefault("Importers", {}).setdefault("WWMI", {}).setdefault("Importer", {})
            )
            if isinstance(importer, dict) and importer.get("xxmi_dll_init_delay") != int(delay_ms):
                _backup(config)
                importer["xxmi_dll_init_delay"] = int(delay_ms)
                config.write_text(
                    json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
                )
                report.changed.append(f"XXMI: xxmi_dll_init_delay={value}")

    if report.changed:
        startup_log.log("coexist: 3DMigoto 提前接管交换链: " + "; ".join(report.changed))
    return report


def restore(wwmi_dir: Path | str) -> CoexistReport:
    """Put the pre-coexist ``d3dx.ini`` / XXMI config back."""
    report = CoexistReport()
    wwmi = Path(wwmi_dir)
    for path in (wwmi / "d3dx.ini", wwmi.parent / "XXMI Launcher Config.json"):
        backup = path.with_name(path.name + BACKUP_SUFFIX)
        if backup.is_file() and path.is_file():
            path.write_bytes(backup.read_bytes())
            backup.unlink()
            report.restored.append(path.name)
    if report.restored:
        startup_log.log("coexist: 已恢复原始初始化延迟: " + ", ".join(report.restored))
    return report


class DelayGuard:
    """Keep ``dll_initialization_delay`` pinned while XXMI is launching.

    Writing ``d3dx.ini`` once is not enough: XXMI Launcher regenerates the
    file from its own template about a second after it starts and puts its
    template values back (500 ms and, on real trees, ``log_level = disabled``).
    The game only reads the file later, when 3DMigoto is injected, so a
    watcher that rewrites it for the first couple of minutes wins the race
    without touching anything else.
    """

    def __init__(
        self,
        thread: threading.Thread,
        stop: threading.Event,
        notes: list[str],
    ) -> None:
        self._thread = thread
        self._stop = stop
        self.notes = notes

    def stop(self) -> None:
        self._stop.set()

    def join(self, timeout: float | None = None) -> None:
        self._thread.join(timeout)


def start_delay_guard(
    wwmi_dir: Path | str,
    delay_ms: int = DEFAULT_DELAY_MS,
    log_level: str = "info",
    ttl: float = 120.0,
    interval: float = 0.15,
) -> DelayGuard:
    """Rewrite ``d3dx.ini`` every time XXMI regenerates it.

    Returns a :class:`DelayGuard`; the thread is a daemon and expires after
    *ttl* seconds, so a forgotten guard cannot rewrite the file forever.
    """
    wwmi = Path(wwmi_dir)
    ini = wwmi / "d3dx.ini"
    value = str(max(1, int(delay_ms)))
    stop = threading.Event()
    notes: list[str] = []
    state = {"key": None}

    def tick() -> None:
        try:
            stat = ini.stat()
        except OSError:
            return
        key = (stat.st_mtime_ns, stat.st_size)
        if key == state["key"]:
            return
        try:
            raw = ini.read_bytes()
        except OSError:
            return
        # A writer may still be flushing; retry on the next tick.
        if len(raw) != stat.st_size:
            return
        try:
            text = raw.decode("utf-8-sig", errors="replace")
        except Exception:
            return
        bom = raw.startswith(b"\xef\xbb\xbf")

        updated, changed = text, False
        for section in ("System", "Include"):
            updated, hit = _set_ini_value(
                updated, section, "dll_initialization_delay", value
            )
            if hit:
                changed = True
                break
        updated, hit = _set_ini_value(updated, "logging", "log_level", log_level)
        changed = changed or hit
        # Unbuffered logging makes "did 3DMigoto initialise" observable while
        # the game is still loading instead of only at process exit.
        updated, hit = _set_ini_value(updated, "logging", "unbuffered", "1")
        changed = changed or hit
        if not changed:
            state["key"] = key
            return

        _backup(ini)
        try:
            _write_text(ini, updated, bom)
        except OSError as exc:
            startup_log.log(f"coexist-guard: 写回 d3dx.ini 失败: {exc}", "WARNING")
            return
        state["key"] = key
        note = (
            f"d3dx.ini: dll_initialization_delay={value} "
            f"log_level={log_level} unbuffered=1"
        )
        if note not in notes:
            notes.append(note)
            startup_log.log("coexist-guard: XXMI 重写后再压回 " + note)

    def run() -> None:
        deadline = time.monotonic() + ttl
        while not stop.is_set() and time.monotonic() < deadline:
            tick()
            stop.wait(interval)

    thread = threading.Thread(target=run, name="d3dx-delay-guard", daemon=True)
    thread.start()
    return DelayGuard(thread, stop, notes)
