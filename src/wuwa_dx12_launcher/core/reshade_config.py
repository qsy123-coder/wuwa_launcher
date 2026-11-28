"""Repair ReShade.ini values that were staged on another machine.

The portable payload is assembled on a developer workstation, so the copied
``WWMI\\reshade\\ReShade.ini`` can keep absolute ``EffectSearchPaths`` /
``TextureSearchPaths`` / preset / cache values from that workstation.  On a
user machine those paths do not exist, ReShade logs

    Failed to resolve search path 'F:\\XXMI\\...' with error code 3

and the preset plus every shader silently fail to load.

Only absolute entries that do not exist locally are rewritten; valid absolute
paths (a user's own XXMI on ``F:``) and relative entries are kept verbatim, so
the file stays meaningful for a developer machine too.
"""

from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path

DEFAULT_SHADERS = r".\reshade-shaders\Shaders\**"
DEFAULT_TEXTURES = r".\reshade-shaders\Textures\**"

_SECTION = re.compile(r"^\s*\[(?P<name>[^\]]+)\]\s*$")
_ENTRY = re.compile(
    r"^(?P<lead>\s*)(?P<key>[^=;#\s][^=]*?)(?P<eq>\s*=\s*)(?P<value>.*?)(?P<tail>\s*)$"
)
_DRIVE = re.compile(r"^[A-Za-z]:[\\/]")

_SECTION_KEYS = {"general"}
_SEARCH_KEYS = {"effectsearchpaths", "texturesearchpaths"}
_PRESET_KEYS = {"presetpath", "startuppresetpath"}
_CACHE_KEYS = {"intermediatecachepath"}


def _split_ending(line: str) -> tuple[str, str]:
    for ending in ("\r\n", "\n", "\r"):
        if line.endswith(ending):
            return line[: -len(ending)], ending
    return line, ""


def _unquote(value: str) -> str:
    text = value.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'":
        text = text[1:-1].strip()
    return text


def is_absolute_path(value: str) -> bool:
    text = _unquote(value)
    if not text:
        return False
    return bool(
        _DRIVE.match(text)
        or text.startswith("\\\\")
        or text.startswith("//")
        or text.startswith("/")
    )


def _probe(value: str) -> str:
    """Turn ``F:\\x\\Shaders\\**`` into ``F:\\x\\Shaders`` for existence tests."""
    text = _unquote(value)
    while text.endswith("*"):
        text = text[:-1]
    return text.rstrip("\\/")


def path_exists(value: str) -> bool:
    probe = _probe(value)
    if not probe:
        return True
    try:
        return Path(probe).exists()
    except OSError:
        return False


def _scrub_list(value: str, default: str, force_relative: bool) -> str:
    parts = [part.strip() for part in value.split(",") if part.strip()]
    kept: list[str] = []
    for part in parts:
        if is_absolute_path(part) and (force_relative or not path_exists(part)):
            continue
        kept.append(part)
    if not kept:
        kept = [default]
    return ",".join(kept)


def _atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = tempfile.NamedTemporaryFile(
        "wb", dir=str(path.parent), prefix=f".{path.name}-", suffix=".tmp", delete=False
    )
    temp = Path(handle.name)
    try:
        with handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, path)
    finally:
        if temp.exists():
            try:
                temp.unlink()
            except OSError:
                pass


def sanitize_reshade_ini(
    path: Path | str,
    *,
    force_relative: bool = False,
    default_shaders: str = DEFAULT_SHADERS,
    default_textures: str = DEFAULT_TEXTURES,
) -> list[str]:
    """Rewrite broken absolute values in ``ReShade.ini``.

    ``force_relative`` drops every absolute value and is used when staging the
    portable payload: the build machine's own ``F:\\XXMI`` exists locally, but
    the packaged copy will run on machines where it does not.

    Returns a list of human-readable changes; an empty list means the file was
    left untouched (missing file, or nothing to fix).
    """
    target = Path(path)
    try:
        raw = target.read_bytes()
    except OSError:
        return []
    bom = raw.startswith(b"\xef\xbb\xbf")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return []

    section = ""
    changes: list[str] = []
    output: list[str] = []
    for line in text.splitlines(keepends=True):
        body, ending = _split_ending(line)
        header = _SECTION.match(body)
        if header:
            section = header.group("name").strip().lower()
            output.append(line)
            continue
        entry = _ENTRY.match(body)
        if entry is None or section not in _SECTION_KEYS:
            output.append(line)
            continue

        key = entry.group("key").strip().lower()
        value = entry.group("value")
        new_value = value
        if key in _SEARCH_KEYS:
            default = default_shaders if key == "effectsearchpaths" else default_textures
            new_value = _scrub_list(value, default, force_relative)
        elif key in _PRESET_KEYS or key in _CACHE_KEYS:
            if value.strip() and is_absolute_path(value) and (
                force_relative or not path_exists(value)
            ):
                new_value = ""
        else:
            output.append(line)
            continue

        if new_value != value:
            changes.append(
                f"{key}: {value.strip() or '(空)'} -> {new_value or '(空)'}"
            )
            output.append(
                f"{entry.group('lead')}{entry.group('key')}{entry.group('eq')}"
                f"{new_value}{ending}"
            )
        else:
            output.append(line)

    if not changes:
        return []
    data = "".join(output).encode("utf-8")
    if bom:
        data = b"\xef\xbb\xbf" + data
    try:
        _atomic_write(target, data)
    except OSError:
        return []
    return changes
