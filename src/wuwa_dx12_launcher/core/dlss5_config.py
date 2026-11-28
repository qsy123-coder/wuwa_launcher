"""Seed and normalise the ``[RenoDX.DLSS5]`` section of ReShade.ini.

The bundled add-on is the v7.x classic build.  A tree that previously ran the
v10.8 add-on keeps ``ConfigVersion=10`` plus the experimental ``NRModel*``
weight keys; that combination made the next launch hang in ``ucrtbase``.  A
missing or incompatible section is replaced with a small, known-good seed:
Neural Rendering on, one stack pass and a 60 % working resolution, which keeps
the D3D11 bridge inside its 500 ms watchdog on laptop GPUs.
"""

from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path

from .win32 import set_readonly

SECTION = "RenoDX.DLSS5"
SEED: tuple[tuple[str, str], ...] = (
    ("ConfigVersion", "8"),
    ("NeuralUplift", "1"),
    ("NRChainedHistory", "1"),
    ("NRPasses", "1"),
    ("NRResolutionScale", "0.6"),
    ("NRLookMode", "0"),
    ("NRLookStabilize", "0"),
)
_SECTION_RE = re.compile(r"^\s*\[([^\]]+)\]\s*$")
_INCOMPATIBLE_PREFIX = "NRModel"


def _split_ending(line: str) -> tuple[str, str]:
    for ending in ("\r\n", "\n", "\r"):
        if line.endswith(ending):
            return line[: -len(ending)], ending
    return line, ""


def _section_bounds(lines: list[str], name: str) -> tuple[int, int] | None:
    start = None
    for index, line in enumerate(lines):
        body, _ = _split_ending(line)
        match = _SECTION_RE.match(body)
        if not match:
            continue
        current = match.group(1).strip().lower()
        if start is None:
            if current == name.lower():
                start = index
            continue
        return start, index
    if start is not None:
        return start, len(lines)
    return None


def _section_values(lines: list[str], start: int, end: int) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in lines[start + 1 : end]:
        body, _ = _split_ending(line)
        if "=" not in body:
            continue
        key, value = body.split("=", 1)
        values[key.strip()] = value.strip()
    return values


def needs_seed(path: Path | str, *, force: bool = False) -> bool:
    target = Path(path)
    try:
        text = target.read_bytes().decode("utf-8-sig", errors="replace")
    except OSError:
        return True
    lines = text.splitlines(keepends=True)
    bounds = _section_bounds(lines, SECTION)
    if bounds is None:
        return True
    if force:
        return True
    values = _section_values(lines, *bounds)
    if any(key.lower().startswith(_INCOMPATIBLE_PREFIX.lower()) for key in values):
        return True
    return values.get("ConfigVersion", "") != "8"


def seed_section(*, force: bool = False) -> str:
    del force
    return "\n".join(f"{key}={value}" for key, value in SEED)


def seed_dlss5_config(path: Path | str, *, force: bool = False) -> bool:
    """Replace an absent/old ``[RenoDX.DLSS5]`` section with the seed.

    Returns ``True`` when the file was rewritten.  Only the DLSS5 section is
    touched; every other section and line ending stays as it was.
    """
    target = Path(path)
    try:
        raw = target.read_bytes()
    except OSError:
        raw = b""
    bom = raw.startswith(b"\xef\xbb\xbf")
    text = raw.decode("utf-8-sig", errors="replace") if raw else ""
    lines = text.splitlines(keepends=True)
    if not needs_seed(target, force=force) and raw:
        return False

    newline = "\r\n" if "\r\n" in text else "\n"
    bounds = _section_bounds(lines, SECTION)
    if bounds is not None:
        start, end = bounds
        lines = lines[:start] + lines[end:]
    # Drop a trailing empty block, then append the seed.
    while lines and not lines[-1].strip():
        lines.pop()
    if lines and not lines[-1].endswith(("\n", "\r")):
        lines[-1] += newline
    lines.append(f"[{SECTION}]{newline}")
    for key, value in SEED:
        lines.append(f"{key}={value}{newline}")

    data = "".join(lines).encode("utf-8")
    if bom:
        data = b"\xef\xbb\xbf" + data
    target.parent.mkdir(parents=True, exist_ok=True)
    handle = tempfile.NamedTemporaryFile(
        "wb", dir=str(target.parent), prefix=f".{target.name}-", suffix=".tmp", delete=False
    )
    temp = Path(handle.name)
    try:
        with handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, target)
    finally:
        if temp.exists():
            try:
                temp.unlink()
            except OSError:
                pass
    return True

def _parse_number(value: str) -> float | None:
    try:
        return float(value.strip().replace(",", "."))
    except (TypeError, ValueError):
        return None


def clamp_performance(
    path: Path | str,
    *,
    max_passes: str = "1",
    max_scale: str = "0.6",
    max_stabilize: str = "0",
) -> list[str]:
    """Force the watchdog-safe NR settings before a launch.

    The v7 add-on reads these from ReShade.ini.  Raising the stack count or the
    working resolution brought back ``D3D11 bridge lost`` and NR/DLSS frame
    alternation; ``NRLookStabilize`` mixes the previous NR frame into the next
    one and shows as scene flicker.  The launcher clamps all three on every
    DX11 start, while leaving the colour/shadow/hue look keys alone.
    """
    target = Path(path)
    try:
        raw = target.read_bytes()
    except OSError:
        return []
    bom = raw.startswith(b"\xef\xbb\xbf")
    text = raw.decode("utf-8-sig", errors="ignore")
    lines = text.splitlines(keepends=True)
    bounds = _section_bounds(lines, SECTION)
    if bounds is None:
        return []
    start, end = bounds
    limits = {
        "NRPasses": max_passes,
        "NRResolutionScale": max_scale,
        "NRLookStabilize": max_stabilize,
    }
    changes: list[str] = []
    seen: set[str] = set()
    newline = "\r\n" if "\r\n" in text else "\n"
    output: list[str] = []
    for index, line in enumerate(lines):
        if not (start < index < end):
            output.append(line)
            continue
        body, ending = _split_ending(line)
        if "=" not in body:
            output.append(line)
            continue
        key, value = body.split("=", 1)
        key = key.strip()
        if key in limits:
            seen.add(key)
            limit = limits[key]
            number = _parse_number(value)
            if number is not None and number > float(limit):
                changes.append(f"{key}: {value.strip()} -> {limit}")
                body = f"{key}={limit}"
        output.append(body + ending)
    for key, limit in limits.items():
        if key in seen:
            continue
        bounds = _section_bounds(output, SECTION)
        insert_at = bounds[1] if bounds else len(output)
        if insert_at > 0 and not output[insert_at - 1].endswith(("\n", "\r")):
            output[insert_at - 1] += newline
        output.insert(insert_at, f"{key}={limit}{newline}")
        changes.append(f"{key}: (缺失) -> {limit}")
    if not changes:
        return []
    try:
        set_readonly(target, False)
    except OSError:
        pass
    data = "".join(output).encode("utf-8")
    if bom:
        data = b"\xef\xbb\xbf" + data
    target.write_bytes(data)
    return changes
