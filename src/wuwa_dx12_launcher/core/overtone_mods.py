"""Bridge between the WWMI mod folder and Overtone's own mod profile.

3DMigoto skips a mod folder whose name starts with ``DISABLED`` because the
WWMI ``d3dx.ini`` carries ``exclude_recursive = DISABLED*``.  Overtone does not
use 3DMigoto's include walk at all: it draws whatever its own
``overtone.profile.toml`` lists under ``[drawn] selected``, matched by the
``id`` stored in each converted mod's ``overtone.mod.toml``.

That is why renaming a folder (JASM, XXMI or by hand) changes DX11 but has no
effect on Overtone, and why a ``DISABLED_`` mod can still be drawn.  This
module keeps the folder prefix and the profile in step:

* ``sync_from_prefix()`` rewrites ``[drawn] selected`` from the folder
  prefixes (used before every Overtone launch and by the "从文件夹同步"
  button).  A Mod the user selected inside Overtone's Home wardrobe while its
  folder stays ``DISABLED_`` keeps its entry: Overtone records the path it
  drew in ``was``, which still matches, so the prefix did not change;
* ``set_enabled()`` / ``apply()`` rename the folder *and* update the profile,
  so one click keeps DX11/JASM and Overtone in agreement.

The profile is a small TOML document Overtone re-reads when it changes, so the
edit also applies while the game is running.  The writer keeps comments and
unrelated sections (``[preset.*]``) byte-for-byte and only replaces the
``selected`` array body plus the ``serial`` counter.
"""

from __future__ import annotations

import copy
import json
import os
import re
import secrets
import tempfile
import threading
import time
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from . import startup_log
from .errors import AppError, ErrorCode

PROFILE_NAME = "overtone.profile.toml"
STATE_DIR = ".overtone"
BACKUP_DIR = "backups"
MOD_TOML = "overtone.mod.toml"
JASM_CONFIG = ".JASM_ModConfig.json"
DISABLED_PREFIX = "DISABLED_"
BACKUP_KEEP = 30

# Overtone 26.1224.0 reads description format 98, which the bundled
# Timbre 26.1224.0 writes.  The library
# records the newest writer of each subsystem in ``.overtone/library.toml``;
# a newer Overtone/Timbre leaves e.g. ``description = 120`` or ``derive = 600``
# there and then the pinned zh-CN runtime goes read-only ("a newer build
# wrote this library"), so Home toggles revert and face saves fail.  The
# runtime names one offending subsystem per launch, hence the table.
# ``derive`` 496 is this build's import derive version (the warning says so).
MIN_DESCRIPTION_FORMAT = 98
LIBRARY_MARKER = "library.toml"
LIBRARY_MARKER_SUPPORT = {
    "description": MIN_DESCRIPTION_FORMAT,
    "derive": 506,
}

# Follow-official mode.  In this mode the launcher deliberately does not own
# the description generation: the official Timbre keeps the runtime and the
# library in lockstep (today 26.1224.0 writes description 97 / derive 506),
# so every description it wrote is readable and must not be judged against
# the pinned 26.1224.0 contract.  The payload also comes from Timbre's own
# %APPDATA%\Overtone\payload; nothing is pinned, quarantined or lowered.
_OFFICIAL_MODE = False


def set_official_mode(enabled: bool) -> None:
    global _OFFICIAL_MODE
    _OFFICIAL_MODE = bool(enabled)


def official_mode() -> bool:
    return _OFFICIAL_MODE


# --------------------------------------------------------------------------- names
def split_disabled(folder: str) -> tuple[str, bool]:
    """Return ``(name, disabled)`` for a mod folder name.

    3DMigoto's exclude pattern is ``DISABLED*``; JASM and XXMI write
    ``DISABLED_``.  Accept both, and keep whatever follows the prefix.
    """
    upper = folder.upper()
    if upper.startswith(DISABLED_PREFIX):
        return folder[len(DISABLED_PREFIX) :], True
    if upper.startswith("DISABLED") and len(folder) > len("DISABLED"):
        rest = folder[len("DISABLED") :].lstrip(" _-")
        if rest:
            return rest, True
    return folder, False


def enabled_folder_name(folder: str) -> str:
    return split_disabled(folder)[0]


def disabled_folder_name(folder: str) -> str:
    name, disabled = split_disabled(folder)
    return folder if disabled else DISABLED_PREFIX + name


def _toml_string(value: str) -> str:
    # JSON string escapes are a subset of TOML basic-string escapes for the
    # characters that can appear in a Windows path.
    return json.dumps(value, ensure_ascii=False)


# --------------------------------------------------------------------------- settings
def _ini_library(text: str, section: str = "Game.wuwa") -> str:
    current = ""
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith((";", "#")):
            continue
        if stripped.startswith("[") and stripped.endswith("]"):
            current = stripped[1:-1].strip()
            continue
        if current == section and "=" in stripped:
            key, _, value = stripped.partition("=")
            if key.strip().lower() == "library":
                return value.strip().strip("\"'")
    return ""


def overtone_settings_file() -> Path | None:
    appdata = os.environ.get("APPDATA")
    if not appdata:
        return None
    return Path(appdata) / "Overtone" / "settings.ini"


def configured_library() -> Path | None:
    """The ``[Game.wuwa] Library=`` folder Overtone imports/draws from."""
    ini = overtone_settings_file()
    if ini is None or not ini.is_file():
        return None
    try:
        text = ini.read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return None
    value = _ini_library(text)
    if not value:
        return None
    return Path(os.path.expandvars(value))


# --------------------------------------------------------------------------- scan
# 3DMigoto's include_recursive loads every ``*.ini`` in a mod folder, so the
# ini is not always named ``mod.ini`` (many packs ship ``<character>.ini``).
# The scan must accept those, or the folder never becomes a mod root: Overtone
# never lists it, and auto-intake never sees it as undescribed.
_NON_MOD_INI = {"d3dx.ini", "d3dx_user.ini", "desktop.ini"}


def has_mod_ini(path: Path) -> bool:
    try:
        for ini in path.glob("*.ini"):
            if ini.is_file() and ini.name.lower() not in _NON_MOD_INI:
                return True
    except OSError:
        pass
    return False


def _looks_like_mod(path: Path) -> bool:
    return (
        (path / JASM_CONFIG).is_file()
        or (path / MOD_TOML).is_file()
        or (path / "mod.ini").is_file()
        or (path / "model.glb").is_file()
        or has_mod_ini(path)
    )


def _is_installer_wrapper(path: Path) -> bool:
    """A JASM download wrapper whose real 3DMigoto Mod sits under ``Mods\\``.

    JASM records the archive it extracted with ``.JASM_ModConfig.json``, but
    some packs keep the actual Mod one level down (``<pack>/Mods/<char>/``).
    Overtone and 3DMigoto read that nested folder; stopping at the wrapper
    made such a Mod look undescribed forever and hid it from the profile.
    A helper folder without a ``Mods`` subfolder (RabbitFX, UID?) is still a
    root: Timbre will report it as undescribable once and it stays out of
    the profile.
    """
    if (path / "model.glb").is_file():
        return False
    if not (path / JASM_CONFIG).is_file():
        return False
    if (path / MOD_TOML).is_file() or has_mod_ini(path):
        return False
    mods = path / "Mods"
    try:
        return mods.is_dir() and any(child.is_dir() for child in mods.iterdir())
    except OSError:
        return False


def iter_mod_roots(root: Path) -> list[Path]:
    """Every mod folder under *root*, stopping at each mod root."""
    found: list[Path] = []
    stack = [Path(root)]
    while stack:
        current = stack.pop()
        try:
            children = sorted(
                current.iterdir(), key=lambda item: item.name.lower()
            )
        except OSError:
            continue
        for item in children:
            try:
                if not item.is_dir() or item.name.startswith("."):
                    continue
            except OSError:
                continue
            if _looks_like_mod(item) and not _is_installer_wrapper(item):
                found.append(item)
            else:
                stack.append(item)
    return sorted(found, key=lambda path: str(path).lower())


_META_RE = re.compile(
    r"(?m)^\s*(id|name|author|object)\s*=\s*"
    r"(\"(?:[^\"\\]|\\.)*\"|'[^'\r\n]*')"
)

# Profile entries are one inline table per line: ``{ id = "...", was = "..." }``.
# Presets use the same shape, so the same two regexes cover ``[drawn]`` and
# ``[preset.*]``.
_PROFILE_ID_RE = re.compile(r'id\s*=\s*"([^"]+)"')
_PROFILE_WAS_RE = re.compile(r'was\s*=\s*"((?:[^"\\]|\\.)*)"')


def read_mod_meta(path: Path) -> dict[str, str]:
    """Read the identity fields from ``overtone.mod.toml`` without tomllib."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {}
    meta: dict[str, str] = {}
    for match in _META_RE.finditer(text[:16384]):
        key = match.group(1)
        if key in meta:
            continue
        raw = match.group(2)
        if raw.startswith("'"):
            meta[key] = raw[1:-1]
        else:
            try:
                meta[key] = json.loads(raw)
            except ValueError:
                meta[key] = raw.strip('"')
    return meta


@dataclass
class OvertoneMod:
    path: Path
    relative: str
    folder: str
    name: str
    enabled: bool
    converted: bool
    readable: bool = False
    mod_id: str = ""
    object: str = ""
    author: str = ""
    in_profile: bool = False

    def to_dict(self) -> dict[str, object]:
        return {
            "path": str(self.path),
            "relative": self.relative,
            "folder": self.folder,
            "name": self.name,
            "enabled": self.enabled,
            "converted": self.converted,
            "readable": self.readable,
            "id": self.mod_id,
            "object": self.object,
            "author": self.author,
            "in_profile": self.in_profile,
        }


# --------------------------------------------------------------------------- profile
@dataclass
class ProfileEntry:
    order: list[str] = field(default_factory=list)
    values: dict[str, str] = field(default_factory=dict)

    def get_str(self, key: str) -> str:
        raw = self.values.get(key)
        if raw is None:
            return ""
        if raw.startswith('"'):
            try:
                return json.loads(raw)
            except ValueError:
                return raw.strip('"')
        return raw.strip()

    def set_str(self, key: str, value: str) -> None:
        if key not in self.values:
            self.order.append(key)
        self.values[key] = _toml_string(value)

    def render(self) -> str:
        parts = [f"{key} = {self.values[key]}" for key in self.order]
        return "{ " + ", ".join(parts) + " }"


@dataclass
class ProfileDoc:
    path: Path
    text: str
    serial: int
    entries: list[ProfileEntry]
    array_start: int  # index just after the opening '['
    array_end: int  # index of the closing ']'


_ENTRY_RE = re.compile(r"\{([^{}]*)\}")
_KV_RE = re.compile(
    r'([A-Za-z0-9_.-]+)\s*=\s*("(?:[^"\\]|\\.)*"|[^,}\n]+)'
)


def _parse_entry(body: str) -> ProfileEntry:
    entry = ProfileEntry()
    for match in _KV_RE.finditer(body):
        key = match.group(1)
        if key in entry.values:
            continue
        entry.order.append(key)
        entry.values[key] = match.group(2).strip()
    return entry


def _extract_array(section: str) -> tuple[int, int] | None:
    match = re.search(r"(?m)^\s*selected\s*=\s*\[", section)
    if not match:
        return None
    open_index = section.index("[", match.start())
    depth = 1
    index = open_index + 1
    in_string = False
    escape = False
    while index < len(section):
        char = section[index]
        if in_string:
            if escape:
                escape = False
            elif char == "\\":
                escape = True
            elif char == '"':
                in_string = False
        elif char == '"':
            in_string = True
        elif char == "[":
            depth += 1
        elif char == "]":
            depth -= 1
            if depth == 0:
                return open_index + 1, index
        index += 1
    return None


def parse_profile_text(path: Path, text: str) -> ProfileDoc:
    match = re.search(r"(?m)^\s*\[drawn\]\s*$", text)
    if not match:
        raise AppError(
            ErrorCode.OVERTONE_MOD_PROFILE,
            "Overtone profile 里没有 [drawn] 段",
            hint="让 Overtone 自己重写一次 profile，或删除它从 .overtone/backups 恢复",
            context={"profile": str(path)},
        )
    section_start = match.end()
    next_header = re.search(r"(?m)^\s*\[", text[section_start:])
    section_end = (
        section_start + next_header.start() if next_header else len(text)
    )
    section = text[section_start:section_end]
    span = _extract_array(section)
    if span is None:
        raise AppError(
            ErrorCode.OVERTONE_MOD_PROFILE,
            "Overtone profile 的 [drawn] 段缺少 selected 数组",
            hint="检查 overtone.profile.toml 是否被手工改坏",
            context={"profile": str(path)},
        )
    array_text = section[span[0] : span[1]]
    entries = [_parse_entry(item.group(1)) for item in _ENTRY_RE.finditer(array_text)]
    serial_match = re.search(r"(?m)^\s*serial\s*=\s*(\d+)", text)
    serial = int(serial_match.group(1)) if serial_match else 0
    return ProfileDoc(
        path=path,
        text=text,
        serial=serial,
        entries=entries,
        array_start=section_start + span[0],
        array_end=section_start + span[1],
    )


def render_array_body(entries: list[ProfileEntry], newline: str = "\n") -> str:
    if not entries:
        return ""
    lines = [""]
    for entry in entries:
        lines.append("  " + entry.render() + ",")
    lines.append("")
    return newline.join(lines)


def with_serial(text: str, serial: int) -> str:
    match = re.search(r"(?m)^([ \t]*serial[ \t]*=[ \t]*)\d+[ \t\r]*$", text)
    if match:
        return text[: match.start()] + match.group(1) + str(serial) + text[match.end() :]
    version = re.search(r"(?m)^[ \t]*version[ \t]*=[^\r\n]*", text)
    if version:
        return text[: version.end()] + f"\nserial = {serial}" + text[version.end() :]
    return f"serial = {serial}\n" + text


_SHARING_VIOLATION = 32
_LOCK_VIOLATION = 33
_REPLACE_BUDGET = 2.0


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = tempfile.NamedTemporaryFile(
        "wb",
        dir=str(path.parent),
        prefix=f".{path.name}-",
        suffix=".tmp",
        delete=False,
    )
    temp_path = Path(handle.name)
    try:
        with handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        _replace_with_retry(temp_path, path)
    finally:
        if temp_path.exists():
            try:
                temp_path.unlink()
            except OSError:
                pass


def _replace_with_retry(temp_path: Path, path: Path) -> None:
    """``os.replace`` with backoff for Overtone's own profile writes.

    Overtone rewrites ``overtone.profile.toml`` from inside the game (Home
    panel toggles).  On Windows a replace that lands while the other writer
    holds the file raises a sharing violation; retrying briefly keeps a
    hot toggle from failing just because the game saved at the same moment.
    """
    delay = 0.05
    deadline = time.monotonic() + _REPLACE_BUDGET
    while True:
        try:
            os.replace(temp_path, path)
            return
        except OSError as exc:
            winerror = getattr(exc, "winerror", None)
            if winerror not in (_SHARING_VIOLATION, _LOCK_VIOLATION):
                raise
            if time.monotonic() >= deadline:
                raise
            time.sleep(delay)
            delay = min(delay * 2, 0.4)


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = tempfile.NamedTemporaryFile(
        "w",
        encoding="utf-8",
        newline="",
        dir=str(path.parent),
        prefix=f".{path.name}-",
        suffix=".tmp",
        delete=False,
    )
    temp_path = Path(handle.name)
    try:
        with handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        _replace_with_retry(temp_path, path)
    finally:
        if temp_path.exists():
            try:
                temp_path.unlink()
            except OSError:
                pass


def _toml_format(path: Path) -> int | None:
    try:
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            head = handle.read(2048)
    except OSError:
        return None
    match = re.search(r"^\s*format\s*=\s*(\d+)", head, re.MULTILINE)
    return int(match.group(1)) if match else None


def _mod_description_format(path: Path) -> int | None:
    return _toml_format(path / MOD_TOML)


def _import_derives(root: Path) -> list[int]:
    """Every ``derive`` a Mod's ``.overtone/import.toml`` declares.

    Walks the whole library because a Mod can sit nested (``Mods/<char>/
    <installer>/Mods/<char>/``): the runtime reads that nested state, and a
    single newer ``derive`` there keeps the whole library read-only.
    """
    found: list[int] = []
    for path in Path(root).rglob("import.toml"):
        if path.parent.name != STATE_DIR:
            continue
        try:
            head = path.read_text(encoding="utf-8", errors="replace")[:2048]
        except OSError:
            continue
        match = re.search(r"^\s*derive\s*=\s*(\d+)", head, re.MULTILINE)
        if match:
            found.append(int(match.group(1)))
    return found


def _marker_is_supported(root: Path, key: str, support: int) -> bool:
    """True when the library holds no data newer than *support* for *key*."""
    if key == "description":
        # Every description counts, including the ``.overtone/base`` copy and
        # descriptions nested inside an installer folder; the runtime reads
        # them all when it picks the library's newest writer.
        for path in root.rglob(MOD_TOML):
            found = _toml_format(path)
            if found is not None and found > support:
                return False
        return True
    if key == "derive":
        return all(value <= support for value in _import_derives(root))
    return False


def description_is_current(path: Path) -> bool:
    """True when this build (Overtone 26.1224.0) reads the Mod's description as-is.

    The runtime names exactly one format it reads: 98.  A description from an
    older Timbre (43/63/66/82) is refused as "older than this build reads", and
    one from a newer self-updated Timbre as "a newer build wrote this".  Both
    must go through Timbre again, so only 98 counts as described.

    In follow-official mode the deployed runtime and Timbre are the same
    generation, so any description Timbre wrote is readable: presence is the
    only test.
    """
    if _OFFICIAL_MODE:
        return (path / MOD_TOML).is_file()
    return _toml_format(path / MOD_TOML) == MIN_DESCRIPTION_FORMAT


_LEGACY_FORMAT_RE = re.compile(rb"(?m)^([ \t]*format[ \t]*=[ \t]*)(\d+)")


_DESCRIPTION_LOCK = threading.Lock()


def _ensure_description_id(path: Path, raw: bytes) -> bytes:
    """Give installed mods a persistent profile key before Timbre hot-sync."""
    if STATE_DIR in path.parts or re.search(rb"(?m)^[ \t]*id[ \t]*=", raw.partition(b"\n[")[0]):
        return raw
    try:
        data = tomllib.loads(raw.decode("utf-8"))
        if "id" in data or not data.get("object") or data.get("format") != MIN_DESCRIPTION_FORMAT:
            return raw
        base = path.parent / STATE_DIR / "base" / MOD_TOML
        key = None
        if base.is_file():
            key = tomllib.loads(base.read_text(encoding="utf-8-sig")).get("id")
    except (ValueError, OSError):
        return raw
    if key is None:
        key = secrets.token_hex(10)
    if not isinstance(key, str) or not key.strip():
        return raw
    newline = b"\r\n" if b"\r\n" in raw else b"\n"
    line = b"id     = " + json.dumps(key, ensure_ascii=False).encode("utf-8")
    end = raw.find(b"\n") + 1 if raw.startswith(b"format") else 0
    return raw[:end] + line + newline + raw[end:]


def upgrade_legacy_descriptions(
    root: Path | str, *, backup: bool = True
) -> list[tuple[Path, int]]:
    """Repair missing IDs too, reporting only actual format upgrades."""
    with _DESCRIPTION_LOCK:
        return _upgrade_descriptions(root, backup=backup)


def _upgrade_descriptions(
    root: Path | str, *, backup: bool = True
) -> list[tuple[Path, int]]:
    """Carry old-format descriptions to ``MIN_DESCRIPTION_FORMAT`` in place.

    Timbre 26.1224.0 carries descriptions from older formats (43..97) to 98
    by rewriting only the ``format = N`` line; its startup migration does not
    run for a Mod archive installed after Timbre's appdata already moved past
    that migration (e.g. the 12-28 Anna/Fleurdelys archives kept format
    91/79 while ``describe_library`` reported them as already described).
    Overtone then refuses them with "older than this build reads".  Mirror
    Timbre's migration: bump the format and supply a missing profile ID,
    and leave a ``*.legacy-<old>-<stamp>.bak`` copy beside the file for
    rollback.  Returns ``(path, old_format)`` pairs.
    """
    if _OFFICIAL_MODE:
        return []
    target_root = Path(root)
    if not target_root.is_dir():
        return []
    changed: list[tuple[Path, int]] = []
    stamp = time.strftime("%Y%m%d-%H%M%S")
    for path in sorted(
        target_root.rglob(MOD_TOML), key=lambda item: str(item).lower()
    ):
        try:
            raw = path.read_bytes()
        except OSError:
            continue
        match = _LEGACY_FORMAT_RE.search(raw)
        if match is None:
            continue
        try:
            old_format = int(match.group(2))
        except ValueError:
            continue
        if old_format <= 0 or old_format > MIN_DESCRIPTION_FORMAT:
            continue
        updated = (
            raw[: match.start()]
            + match.group(1)
            + str(MIN_DESCRIPTION_FORMAT).encode("ascii")
            + raw[match.end() :]
        )
        updated = _ensure_description_id(path, updated)
        if updated == raw:
            continue
        if backup:
            target = path.with_name(
                f"{path.name}.legacy-{old_format}-{stamp}.bak"
            )
            counter = 1
            while target.exists():
                target = path.with_name(
                    f"{path.name}.legacy-{old_format}-{stamp}-{counter}.bak"
                )
                counter += 1
            try:
                target.write_bytes(raw)
            except OSError:
                continue
        try:
            if path.read_bytes() != raw:
                continue
            _atomic_write_bytes(path, updated)
        except OSError:
            continue
        if old_format < MIN_DESCRIPTION_FORMAT:
            changed.append((path, old_format))
        else:
            startup_log.log(f"overtone: 已补全 Mod 描述 ID: {path}")
    if changed:
        startup_log.log(
            f"overtone: 已把 {len(changed)} 个旧格式描述升级为 "
            f"format {MIN_DESCRIPTION_FORMAT}: "
            + ", ".join(
                f"{path.name}({old}->{MIN_DESCRIPTION_FORMAT})"
                for path, old in changed[:6]
            )
        )
    return changed


_HEADER_SECTION_RE = re.compile(r"(?m)^\s*\[")
_DESCRIPTION_NAME_RE = re.compile(
    r'(?m)^[ \t]*name[ \t]*=[ \t]*"((?:[^"\\]|\\.)*)"'
)


def ensure_disabled_description_name(path: Path) -> bool:
    """Give a ``DISABLED_`` Mod a clean ``name`` in its description.

    Overtone's Wardrobe/Home shows the description's ``name``; when it is
    missing the model falls back to the folder name, so a JASM-disabled Mod
    appeared as ``DISABLED_xxx``.  Timbre never writes ``name`` for most Mods,
    so the launcher adds it when (and only when) the folder is disabled.  An
    existing custom name is kept; one that was copied from the prefixed folder
    is stripped.
    """
    name, disabled = split_disabled(path.name)
    if not disabled:
        return False
    toml = path / MOD_TOML
    if not toml.is_file():
        return False
    try:
        text = toml.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    section = _HEADER_SECTION_RE.search(text)
    header_end = section.start() if section else len(text)
    header = text[:header_end]
    match = _DESCRIPTION_NAME_RE.search(header)
    current = ""
    if match:
        try:
            current = json.loads(f'"{match.group(1)}"')
        except ValueError:
            current = match.group(1)
        clean, was_disabled = split_disabled(current)
        if not was_disabled:
            return False
        clean = clean.strip() or name
        new_text = (
            text[: match.start(1)] + _toml_string(clean)[1:-1] + text[match.end(1) :]
        )
    else:
        newline = "\r\n" if "\r\n" in text else "\n"
        line = f"name   = {_toml_string(name)}{newline}"
        anchor = re.search(r"(?m)^[ \t]*id[ \t]*=[^\r\n]*", header)
        if anchor is None:
            anchor = re.search(r"(?m)^[ \t]*format[ \t]*=[^\r\n]*", header)
        if anchor is None:
            return False
        insert_at = anchor.end()
        if text[insert_at : insert_at + 2] == "\r\n":
            insert_at += 2
        elif text[insert_at : insert_at + 1] == "\n":
            insert_at += 1
        else:
            line = newline + line
        new_text = text[:insert_at] + line + text[insert_at:]
    if new_text == text:
        return False
    # Overtone may hold the description briefly while it re-reads the library;
    # the same short backoff the shadow write-back uses is enough.
    for delay in (0.0, 0.1, 0.3):
        if delay:
            time.sleep(delay)
        try:
            _atomic_write(toml, new_text)
            return True
        except OSError:
            continue
    return False


def description_file_format(toml: Path) -> int | None:
    """The ``format = N`` a description file declares, if any."""
    return _toml_format(toml)


def description_file_is_current(toml: Path) -> bool:
    """True when the deployed runtime can read this exact description file.

    ``description_is_current`` works on a Mod folder (``<mod>/overtone.mod.toml``);
    the shadow intake writes descriptions that can sit in a nested folder, so
    it needs the same test on the file Timbre actually wrote.
    """
    if _OFFICIAL_MODE:
        return Path(toml).is_file()
    return _toml_format(Path(toml)) == MIN_DESCRIPTION_FORMAT


def description_file_is_too_new(toml: Path) -> bool:
    """True when *toml* was written by a newer build (format > 98)."""
    if _OFFICIAL_MODE:
        # The official runtime reads whatever the official Timbre writes.
        return False
    version = _toml_format(toml)
    return version is not None and version > MIN_DESCRIPTION_FORMAT


def description_is_too_new(path: Path) -> bool:
    """True when the Mod carries a description a newer build wrote (> 98).

    Unlike an old-format description, Timbre refuses to rewrite this one
    ("the description states format 120, which a newer build wrote"), so the
    launcher has to move it aside before the intake gets a fresh 98.
    """
    return description_file_is_too_new(path / MOD_TOML)


def newer_description_files(root: Path | str) -> list[Path]:
    """Every ``overtone.mod.toml`` under *root* written by a newer build."""
    if _OFFICIAL_MODE:
        return []
    found: list[Path] = []
    for path in Path(root).rglob(MOD_TOML):
        value = _toml_format(path)
        if value is not None and value > MIN_DESCRIPTION_FORMAT:
            found.append(path)
    return sorted(found, key=lambda item: str(item).lower())


def newer_import_files(root: Path | str) -> list[Path]:
    """Every ``.overtone/import.toml`` whose ``derive`` is newer than ours."""
    if _OFFICIAL_MODE:
        return []
    support = LIBRARY_MARKER_SUPPORT["derive"]
    found: list[Path] = []
    for path in Path(root).rglob("import.toml"):
        if path.parent.name != STATE_DIR:
            continue
        try:
            head = path.read_text(encoding="utf-8", errors="replace")[:2048]
        except OSError:
            continue
        match = re.search(r"^\s*derive\s*=\s*(\d+)", head, re.MULTILINE)
        if match and int(match.group(1)) > support:
            found.append(path)
    return sorted(found, key=lambda item: str(item).lower())


def newer_metadata_files(root: Path | str) -> list[Path]:
    return newer_description_files(root) + newer_import_files(root)


def quarantine_newer_metadata(root: Path | str) -> list[tuple[Path, Path]]:
    """Rename newer-build metadata aside so this build may rewrite it.

    Timbre 26.1224.0 will not overwrite a newer-format description and the
    runtime refuses to lower ``.overtone/library.toml`` while one exists, so
    the whole library stays read-only ("this build leaves the library alone").
    Renaming the file keeps the old bytes on disk for a manual rollback while
    making the folder describable again.  Returns ``(original, backup)`` pairs.
    """
    moved: list[tuple[Path, Path]] = []
    stamp = time.strftime("%Y%m%d-%H%M%S")
    for path in newer_metadata_files(root):
        base = f"{path.name}.newer-{stamp}.bak"
        target = path.with_name(base)
        counter = 1
        while target.exists():
            target = path.with_name(f"{base}-{counter}")
            counter += 1
        try:
            os.replace(path, target)
        except OSError:
            continue
        moved.append((path, target))
    return moved


def restore_quarantined(moved: list[tuple[Path, Path]]) -> int:
    """Put renamed metadata back after a failed Timbre start."""
    restored = 0
    for origin, backup in reversed(moved):
        try:
            if origin.exists():
                # A fresh description already landed; the backup is obsolete.
                backup.unlink()
                continue
            os.replace(backup, origin)
            restored += 1
        except OSError:
            continue
    return restored


_QUARANTINED_DESC_RE = re.compile(
    r"^overtone\.mod\.toml\.newer-\d{8}-\d{6}(?:-\d+)?\.bak$"
)


def recover_quarantined_descriptions(root: Path | str) -> list[Path]:
    """Put back a quarantined description once this build can read it.

    An older release renamed a newer-format description to
    ``overtone.mod.toml.newer-<stamp>.bak`` before a runtime that could not
    read it (e.g. 26.1212.1 saw format 92 from a newer Timbre and moved it
    aside).  After the launcher upgrades, the backup's format may be readable
    again (92 <= 98).  A native Mod made of ``model.glb`` and no ini has no
    other handle: Timbre only takes it in when it carries a description, so
    without this restore the folder stays invisible to Timbre forever.

    Only backups whose ``format`` the current build can read are restored,
    the newest compatible backup wins when several exist, and an existing
    ``overtone.mod.toml`` is never overwritten.  Returns the restored paths.
    """
    target_root = Path(root)
    if not target_root.is_dir():
        return []
    chosen: dict[Path, Path] = {}
    for backup in target_root.rglob("overtone.mod.toml.newer-*.bak"):
        if not _QUARANTINED_DESC_RE.match(backup.name):
            continue
        version = _toml_format(backup)
        if version is None:
            continue
        if not _OFFICIAL_MODE and version > MIN_DESCRIPTION_FORMAT:
            continue
        original = backup.with_name("overtone.mod.toml")
        if original.exists():
            continue
        current = chosen.get(original)
        if current is None or backup.name > current.name:
            chosen[original] = backup
    restored: list[Path] = []
    for original, backup in sorted(chosen.items(), key=lambda item: str(item[0]).lower()):
        try:
            os.replace(backup, original)
            restored.append(original)
        except OSError:
            continue
    return restored


def strip_newer_metadata(root: Path | str) -> int:
    """Delete newer-build metadata inside a throw-away staging tree."""
    removed = 0
    for path in newer_metadata_files(root):
        try:
            path.unlink()
            removed += 1
        except OSError:
            continue
    return removed


def normalize_library_marker(root: Path | str) -> str:
    """Lower newer build markers so this build may write the library.

    Overtone keeps ``<library>/.overtone/library.toml`` with one number per
    library subsystem ("the newest build that wrote this").  Our pinned zh-CN
    runtime is 26.1224.0; a marker left by a newer Overtone/Timbre turns the
    whole library
    read-only: Home toggles flip back, face/preset saves fail, and Mods that
    still need a native import never finish it -- with nothing in the UI
    saying why.

    A number is lowered only when the library's own data for that subsystem
    is still readable (all Mod descriptions at 98 or older, every
    ``import.toml`` derive at 506 or older), so a genuinely newer library is
    left alone.  A timestamped copy of the old marker is kept beside it.
    Returns the lowered stanzas ("" when unchanged).
    """
    if _OFFICIAL_MODE:
        # The marker names the generation the official Timbre just wrote;
        # lowering it would make the official runtime treat its own library
        # as newer/older than itself.
        return ""
    marker = Path(root) / STATE_DIR / LIBRARY_MARKER
    try:
        text = marker.read_text(encoding="utf-8")
    except OSError:
        return ""
    targets: list[tuple[re.Match[str], int]] = []
    for key, support in LIBRARY_MARKER_SUPPORT.items():
        match = re.search(rf"(?m)^[ \t]*{key}[ \t]*=[ \t]*(\d+)", text)
        if not match or int(match.group(1)) <= support:
            continue
        if not _marker_is_supported(Path(root), key, support):
            return ""
        targets.append((match, support))
    if not targets:
        return ""
    lowered = text
    # Replace from the end so earlier match offsets stay valid.
    for match, support in sorted(targets, key=lambda item: item[0].start(), reverse=True):
        key = match.group(0).split("=", 1)[0].strip()
        lowered = (
            lowered[: match.start()]
            + f"{key} = {support}"
            + lowered[match.end() :]
        )
    stamp = time.strftime("%Y%m%d-%H%M%S")
    backup = marker.with_name(f"{LIBRARY_MARKER}.before-{stamp}.bak")
    try:
        backup.write_bytes(text.encode("utf-8"))
        _atomic_write(marker, lowered)
    except OSError:
        return ""
    return "; ".join(match.group(0).strip() for match, _ in targets)


# --------------------------------------------------------------------------- reports
@dataclass
class ModSyncReport:
    library: str = ""
    profile: str = ""
    written: bool = False
    skipped: str = ""
    serial_before: int = 0
    serial_after: int = 0
    total: int = 0
    enabled: int = 0
    disabled: int = 0
    converted: int = 0
    active: int = 0
    added: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    refreshed: list[str] = field(default_factory=list)
    unmatched: list[str] = field(default_factory=list)
    unconverted: list[str] = field(default_factory=list)
    unreadable: list[str] = field(default_factory=list)
    inconsistent: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    marker_lowered: str = ""
    remapped: int = 0
    legacy_upgraded: list[str] = field(default_factory=list)

    def summary(self) -> str:
        if self.skipped:
            return f"Mod 同步跳过：{self.skipped}"
        if self.marker_lowered:
            return (
                f"Mod 同步：库标记 {self.marker_lowered} 已降为 {MIN_DESCRIPTION_FORMAT}"
                f"（否则 Overtone 只读），当前激活 {self.active} 个"
            )
        if self.legacy_upgraded:
            return (
                f"Mod 同步：已升级 {len(self.legacy_upgraded)} 个旧格式描述"
                f"（format < {MIN_DESCRIPTION_FORMAT}），Overtone 激活 {self.active} 个"
            )
        if self.errors:
            return "Mod 同步：" + "；".join(self.errors[:3])
        if self.unreadable:
            return (
                f"Mod 同步：{len(self.unreadable)} 个 Mod 的描述当前运行时读不了"
                f"（需要 Timbre 重描述），Overtone 激活 {self.active} 个"
            )
        if not self.written:
            return f"Mod 同步：已一致（Overtone 激活 {self.active} 个）"
        return (
            f"Mod 同步：+{len(self.added)} -{len(self.removed)} "
            f"≈{len(self.refreshed)}，Overtone 现在激活 {self.active} 个"
        )

    def to_dict(self) -> dict[str, object]:
        return {
            "library": self.library,
            "profile": self.profile,
            "written": self.written,
            "skipped": self.skipped,
            "serial_before": self.serial_before,
            "serial_after": self.serial_after,
            "total": self.total,
            "enabled": self.enabled,
            "disabled": self.disabled,
            "converted": self.converted,
            "active": self.active,
            "added": self.added,
            "removed": self.removed,
            "refreshed": self.refreshed,
            "unmatched": self.unmatched,
            "unconverted": self.unconverted,
            "unreadable": self.unreadable,
            "inconsistent": self.inconsistent,
            "errors": self.errors,
            "marker_lowered": self.marker_lowered,
            "remapped": self.remapped,
            "legacy_upgraded": self.legacy_upgraded,
        }


@dataclass
class ModChange:
    name: str
    relative: str
    enabled: bool
    renamed: bool = False
    profile_written: bool = False
    skipped: str = ""
    error: str = ""

    def to_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "relative": self.relative,
            "enabled": self.enabled,
            "renamed": self.renamed,
            "profile_written": self.profile_written,
            "skipped": self.skipped,
            "error": self.error,
        }


@dataclass
class ApplyReport:
    written: bool = False
    changes: list[ModChange] = field(default_factory=list)
    serial_before: int = 0
    serial_after: int = 0

    def summary(self) -> str:
        done = [c for c in self.changes if not c.error]
        failed = [c for c in self.changes if c.error]
        if failed:
            return f"已处理 {len(done)} 个，失败 {len(failed)} 个"
        return f"已处理 {len(done)} 个 Mod"

    def to_dict(self) -> dict[str, object]:
        return {
            "written": self.written,
            "serial_before": self.serial_before,
            "serial_after": self.serial_after,
            "changes": [change.to_dict() for change in self.changes],
        }


# --------------------------------------------------------------------------- library
class OvertoneModLibrary:
    """A folder holding converted Overtone mods and ``overtone.profile.toml``."""

    def __init__(self, root: Path | str, profile: Path | str | None = None) -> None:
        self.root = Path(root)
        self.profile = Path(profile) if profile else self.root / PROFILE_NAME

    # ------------------------------------------------------------ discovery
    @classmethod
    def discover(
        cls,
        config=None,
        wwmi_dir: Path | str | None = None,
        explicit: Path | str | None = None,
    ) -> "OvertoneModLibrary | None":
        """Find the Overtone library root.

        An explicit path (CLI ``--overtone-library``) or the configured
        ``overtone_library`` is authoritative: when it does not exist the
        answer is "no library", never a silent fallback to another folder.
        Only the automatic candidates (Overtone's settings.ini, then
        ``<WWMI>\\Mods``) are probed in order.
        """
        if explicit is not None:
            path = Path(explicit)
            return cls(path) if path.is_dir() else None
        if config is not None:
            configured = getattr(config, "overtone_library", "") or ""
            if configured:
                path = Path(configured)
                return cls(path) if path.is_dir() else None
        candidates: list[Path] = []
        from_settings = configured_library()
        if from_settings is not None:
            candidates.append(from_settings)
        if wwmi_dir:
            candidates.append(Path(wwmi_dir) / "Mods")
        for candidate in candidates:
            try:
                if not candidate.is_dir():
                    continue
            except OSError:
                continue
            if (
                (candidate / PROFILE_NAME).is_file()
                or (candidate / STATE_DIR).is_dir()
                or _looks_like_mod(candidate)
                or any(child.is_dir() for child in candidate.iterdir())
            ):
                return cls(candidate)
        return None

    # ------------------------------------------------------------ state
    def has_profile(self) -> bool:
        return self.profile.is_file()

    def read_profile(self) -> ProfileDoc:
        if not self.profile.is_file():
            raise AppError(
                ErrorCode.OVERTONE_MOD_PROFILE,
                "没有找到 Overtone 的 overtone.profile.toml",
                hint=(
                    "先用 Overtone 模式启动一次游戏，让 Overtone 建立 profile；"
                    "或在设置里指定 Overtone 库目录"
                ),
                context={"profile": str(self.profile), "library": str(self.root)},
            )
        try:
            text = self.profile.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            raise AppError(
                ErrorCode.OVERTONE_MOD_PROFILE,
                "Overtone profile 读取失败",
                hint="检查文件权限，或关闭游戏后重试",
                detail=str(exc),
                context={"profile": str(self.profile)},
            ) from exc
        return parse_profile_text(self.profile, text)

    def scan(self, entries: list[ProfileEntry] | None = None) -> list[OvertoneMod]:
        if entries is None:
            if self.has_profile():
                try:
                    entries = self.read_profile().entries
                except AppError:
                    entries = []
            else:
                entries = []
        ids = {entry.get_str("id") for entry in entries if entry.get_str("id")}
        mods: list[OvertoneMod] = []
        for path in iter_mod_roots(self.root):
            folder = path.name
            name, disabled = split_disabled(folder)
            toml_path = path / MOD_TOML
            converted = toml_path.is_file()
            meta = read_mod_meta(toml_path) if converted else {}
            relative = path.relative_to(self.root).as_posix()
            mod_id = meta.get("id", "")
            mods.append(
                OvertoneMod(
                    path=path,
                    relative=relative,
                    folder=folder,
                    name=meta.get("name") or name,
                    enabled=not disabled,
                    converted=converted,
                    readable=converted and description_is_current(path),
                    mod_id=mod_id,
                    object=meta.get("object", ""),
                    author=meta.get("author", ""),
                    in_profile=bool(mod_id and mod_id in ids),
                )
            )
        return mods

    def status(self) -> dict[str, object]:
        profile_exists = self.has_profile()
        entries: list[ProfileEntry] = []
        if profile_exists:
            try:
                entries = self.read_profile().entries
            except AppError as exc:
                return {
                    "library": str(self.root),
                    "profile": str(self.profile),
                    "profile_exists": True,
                    "error": str(exc),
                    "mods": [],
                }
        mods = self.scan(entries)
        active = [m for m in mods if m.enabled and m.readable and m.in_profile]
        inconsistent = [
            m
            for m in mods
            if m.readable
            and ((m.enabled and not m.in_profile) or (not m.enabled and m.in_profile))
        ]
        return {
            "library": str(self.root),
            "profile": str(self.profile),
            "profile_exists": profile_exists,
            "total": len(mods),
            "enabled": sum(1 for m in mods if m.enabled),
            "disabled": sum(1 for m in mods if not m.enabled),
            "converted": sum(1 for m in mods if m.converted),
            "active": len(active),
            "inconsistent": [m.name for m in inconsistent],
            "mods": [m.to_dict() for m in mods],
        }

    # ------------------------------------------------------------ profile write
    def _backup_profile(self, text: str) -> Path | None:
        directory = self.root / STATE_DIR / BACKUP_DIR
        try:
            directory.mkdir(parents=True, exist_ok=True)
        except OSError:
            return None
        stamp = int(time.time())
        target = directory / f"{PROFILE_NAME}.{stamp}"
        counter = 1
        while target.exists():
            target = directory / f"{PROFILE_NAME}.{stamp}-{counter}"
            counter += 1
        try:
            _atomic_write(target, text)
        except OSError:
            return None
        self._prune_backups(directory)
        return target

    @staticmethod
    def _prune_backups(directory: Path) -> None:
        try:
            backups = sorted(
                (
                    item
                    for item in directory.iterdir()
                    if item.is_file() and item.name.startswith(PROFILE_NAME + ".")
                ),
                key=lambda item: item.stat().st_mtime,
                reverse=True,
            )
        except OSError:
            return
        for stale in backups[BACKUP_KEEP:]:
            try:
                stale.unlink()
            except OSError:
                pass

    def _write_entries(
        self, doc: ProfileDoc, entries: list[ProfileEntry]
    ) -> tuple[int, int]:
        newline = "\r\n" if "\r\n" in doc.text else "\n"
        body = render_array_body(entries, newline=newline)
        text = doc.text[: doc.array_start] + body + doc.text[doc.array_end :]
        new_serial = doc.serial + 1
        text = with_serial(text, new_serial)
        self._backup_profile(doc.text)
        try:
            _atomic_write(self.profile, text)
        except OSError as exc:
            raise AppError(
                ErrorCode.OVERTONE_MOD_PROFILE,
                "写入 overtone.profile.toml 失败",
                hint="检查文件是否只读或被游戏占用，关闭游戏后重试",
                detail=str(exc),
                context={"profile": str(self.profile)},
            ) from exc
        return doc.serial, new_serial

    def touch_serial(self) -> tuple[int, int] | None:
        """Bump ``serial`` without touching ``[drawn]``.

        Overtone reloads when the profile file moves; a write that changes
        nothing else can still be missed if the watcher coalesced it with the
        runtime's own write.  One extra serial is the cheapest way to ask the
        running host to read the library again.
        """
        try:
            doc = self.read_profile()
        except AppError:
            return None
        text = with_serial(doc.text, doc.serial + 1)
        try:
            self._backup_profile(doc.text)
        except OSError:
            pass
        for delay in (0.0, 0.1, 0.3):
            if delay:
                time.sleep(delay)
            try:
                _atomic_write(self.profile, text)
                return doc.serial, doc.serial + 1
            except OSError:
                continue
        return None

    def _commit(
        self, transform
    ) -> tuple[bool, int, int, list[str], list[str], list[str]]:
        """Read-modify-write ``[drawn]`` with a retry when Overtone writes too.

        *transform* takes a deep copy of the entries and mutates it, returning
        ``(changed, added, removed, refreshed)``.  The profile is re-read when
        its mtime changed between read and write so an in-game toggle is not
        silently overwritten.
        """
        added: list[str] = []
        removed: list[str] = []
        refreshed: list[str] = []
        for _ in range(3):
            doc = self.read_profile()
            before = self._profile_stamp()
            entries = copy.deepcopy(doc.entries)
            changed, local_added, local_removed, local_refreshed = transform(entries)
            added, removed, refreshed = local_added, local_removed, local_refreshed
            if not changed:
                return False, 0, doc.serial, added, removed, refreshed
            if self._profile_stamp() != before:
                continue
            serial_before, serial_after = self._write_entries(doc, entries)
            return True, serial_before, serial_after, added, removed, refreshed
        raise AppError(
            ErrorCode.OVERTONE_MOD_PROFILE,
            "Overtone 正在写 profile，稍后再试",
            hint="关闭游戏或等 Overtone 保存完再点一次",
            context={"profile": str(self.profile)},
        )

    def _profile_stamp(self) -> tuple[int, int] | None:
        try:
            stat = self.profile.stat()
        except OSError:
            return None
        return stat.st_mtime_ns, stat.st_size

    # ------------------------------------------------------------ sync
    def remap_profile_ids(self) -> int:
        """Follow a Mod whose ``id`` changed to the new description.

        Timbre mints a fresh, time-based id whenever it describes a Mod from
        scratch — which is exactly what happens after a newer build's
        newer-format description is moved aside and rewritten at 98.  The
        launcher's profile (``[drawn]``) and Overtone's presets keep the path
        they drew in ``was``, so entries can follow the Mod to its new id
        instead of being dropped and re-added empty.
        """
        if not self.has_profile():
            return 0
        try:
            text = self.profile.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return 0
        by_relative: dict[str, str] = {}
        current_ids: set[str] = set()
        for mod in self.scan([]):
            if not (mod.readable and mod.mod_id):
                continue
            current_ids.add(mod.mod_id)
            relative = mod.relative.replace("\\", "/")
            by_relative.setdefault(relative, mod.mod_id)
            by_relative.setdefault(relative.casefold(), mod.mod_id)
        if not by_relative:
            return 0
        changed = 0
        lines: list[str] = []
        for line in text.splitlines(keepends=True):
            id_match = _PROFILE_ID_RE.search(line)
            was_match = _PROFILE_WAS_RE.search(line)
            if id_match is None or was_match is None:
                lines.append(line)
                continue
            old = id_match.group(1)
            if old in current_ids:
                lines.append(line)
                continue
            raw = was_match.group(1)
            try:
                was = json.loads(f'"{raw}"')
            except ValueError:
                was = raw
            was = was.replace("\\", "/")
            new = by_relative.get(was) or by_relative.get(was.casefold())
            if not new or new == old:
                lines.append(line)
                continue
            lines.append(
                line[: id_match.start(1)] + new + line[id_match.end(1) :]
            )
            changed += 1
        if not changed:
            return 0
        updated = "".join(lines)
        serial = re.search(r"(?m)^[ \t]*serial[ \t]*=[ \t]*(\d+)", text)
        if serial:
            updated = with_serial(updated, int(serial.group(1)) + 1)
        try:
            self._backup_profile(text)
            _atomic_write(self.profile, updated)
        except OSError:
            return 0
        return changed

    def sync_from_prefix(self) -> ModSyncReport:
        """Make ``[drawn] selected`` follow the ``DISABLED_`` folder prefixes.

        A Mod selected in Overtone's Home wardrobe while its folder stays
        ``DISABLED_`` (the launcher describes disabled Mods on purpose) keeps
        its entry: Overtone records the path it drew in ``was``, and that path
        still matches the folder, so the prefix never changed after the
        selection.  Only a folder renamed after its entry was written no
        longer matches and is removed.
        """
        report = ModSyncReport(
            library=str(self.root), profile=str(self.profile)
        )
        # JASM disables a Mod by prefixing its folder; Overtone Home would show
        # that prefix because it falls back to the folder when the description
        # has no `name`.  Give disabled Mods a clean display name before the
        # profile is written, so the same reload that applies the toggle also
        # fixes the Wardrobe row.
        normalized = 0
        try:
            for path in iter_mod_roots(self.root):
                try:
                    if ensure_disabled_description_name(path):
                        normalized += 1
                except OSError:
                    pass
        except OSError:
            pass
        # Runs before the runtime reads the library on the next launch: a
        # marker left by a newer build would keep it read-only (toggles flip
        # back, face saves fail) even though every Mod is description 98.
        try:
            report.marker_lowered = normalize_library_marker(self.root)
        except Exception:
            report.marker_lowered = ""
        try:
            upgraded = upgrade_legacy_descriptions(self.root)
        except Exception as exc:  # noqa: BLE001
            upgraded = []
            startup_log.log(
                f"overtone: 升级旧格式描述失败: {exc}", "WARNING"
            )
        if upgraded:
            report.legacy_upgraded = [
                f"{path.relative_to(self.root)} ({old}->{MIN_DESCRIPTION_FORMAT})"
                for path, old in upgraded
            ]
        # A re-described Mod gets a new id; the profile follows it by the
        # ``was`` path before the transform below would drop the old entry.
        try:
            report.remapped = self.remap_profile_ids()
        except Exception:
            report.remapped = 0
        if not self.has_profile():
            report.skipped = "库目录里没有 overtone.profile.toml"
            return report
        doc = self.read_profile()
        report.serial_before = doc.serial
        report.serial_after = doc.serial
        mods = self.scan(doc.entries)
        report.total = len(mods)
        report.enabled = sum(1 for mod in mods if mod.enabled)
        report.disabled = sum(1 for mod in mods if not mod.enabled)
        report.converted = sum(1 for mod in mods if mod.converted)
        report.unconverted = [mod.name for mod in mods if not mod.converted]
        # A description the deployed runtime refuses (older formats like 43,
        # 43/63/66/82, or a newer build's) must not enter ``[drawn]``: the profile
        # would name an id the
        # runtime cannot load, and the whole library can drop to "0 mods drawn".
        report.unreadable = [mod.name for mod in mods if mod.converted and not mod.readable]

        by_id = {mod.mod_id: mod for mod in mods if mod.readable and mod.mod_id}
        final_state: list[set[str]] = []

        def transform(entries: list[ProfileEntry]):
            added: list[str] = []
            removed: list[str] = []
            refreshed: list[str] = []
            kept: list[ProfileEntry] = []
            seen: set[str] = set()
            for entry in entries:
                mod_id = entry.get_str("id")
                mod = by_id.get(mod_id)
                if mod is None:
                    # The folder is gone (deleted, moved out of the library or
                    # replaced by a Mod with a new id).  Keeping the entry
                    # left a dead Mod in Home until the next full rescan;
                    # dropping it is what makes deletion hot.  A vanished
                    # library root never reaches here (the watcher skips it).
                    label = entry.get_str("was") or mod_id
                    removed.append(label)
                    if mod_id:
                        report.unmatched.append(label)
                    continue
                if not mod.enabled:
                    was = entry.get_str("was").replace("\\", "/")
                    if not was or was == mod.relative:
                        # Selected in Overtone's Home while the folder already
                        # carried DISABLED_ (or Overtone omitted `was`): a
                        # Home selection, not a rename.  Keep it; Overtone
                        # draws by the profile.
                        if mod_id in seen:
                            continue
                        seen.add(mod_id)
                        kept.append(entry)
                        continue
                    removed.append(mod.name)
                    continue
                if mod_id in seen:
                    continue
                seen.add(mod_id)
                if entry.get_str("was") != mod.relative:
                    entry.set_str("was", mod.relative)
                    refreshed.append(mod.name)
                kept.append(entry)
            for mod in mods:
                if not (mod.readable and mod.enabled and mod.mod_id):
                    continue
                if mod.mod_id in seen:
                    continue
                entry = ProfileEntry()
                entry.set_str("id", mod.mod_id)
                entry.set_str("was", mod.relative)
                kept.append(entry)
                seen.add(mod.mod_id)
                added.append(mod.name)
            entries[:] = kept
            final_state.clear()
            final_state.append(
                {entry.get_str("id") for entry in kept if entry.get_str("id")}
            )
            return bool(added or removed or refreshed), added, removed, refreshed

        written, serial_before, serial_after, added, removed, refreshed = self._commit(
            transform
        )
        if normalized and not written:
            # The description changed but [drawn] did not.  Overtone ignores a
            # change to a file the plan was built from, so bump the serial to
            # make it read the library again and pick up the clean name.
            touched = self.touch_serial()
            if touched is not None:
                written = True
                serial_before, serial_after = touched
        report.written = written
        report.serial_before = serial_before
        report.serial_after = serial_after
        report.added = sorted(added)
        report.removed = sorted(removed)
        report.refreshed = sorted(refreshed)
        report.unmatched = sorted(set(report.unmatched))
        report.active = len(
            [mod for mod in mods if mod.enabled and mod.readable and mod.mod_id]
        )
        # Report the state the profile is in *after* the write, so a
        # successful sync does not claim the mods it just fixed are still
        # inconsistent.  The transform leaves the final id set behind.
        final_ids = (
            final_state[-1]
            if final_state
            else {entry.get_str("id") for entry in doc.entries}
        )
        report.inconsistent = sorted(
            mod.name
            for mod in mods
            if mod.readable
            and (
                (mod.enabled and mod.mod_id not in final_ids)
                or (not mod.enabled and mod.mod_id in final_ids)
            )
        )
        return report

    # ------------------------------------------------------------ toggles
    @staticmethod
    def resolve(mods: list[OvertoneMod], selector: str) -> OvertoneMod:
        raw = (selector or "").strip().strip('"')
        if not raw:
            raise AppError(
                ErrorCode.OVERTONE_MOD_NOT_FOUND,
                "没有指定 Mod 名称",
                hint="用 --mods 查看名称，或直接写文件夹名",
            )
        variants = {raw, raw.replace("\\", "/"), raw.strip("/").strip("\\")}
        for mod in mods:
            if mod.relative in variants or mod.folder == raw or mod.name == raw:
                return mod
        low = raw.lower()
        exact = [
            mod
            for mod in mods
            if mod.relative.lower() == low
            or mod.folder.lower() == low
            or mod.name.lower() == low
        ]
        matches = exact or [
            mod
            for mod in mods
            if low in mod.relative.lower() or low in mod.name.lower()
        ]
        if len(matches) == 1:
            return matches[0]
        if not matches:
            raise AppError(
                ErrorCode.OVERTONE_MOD_NOT_FOUND,
                f"没有找到 Mod：{selector}",
                hint="用 --mods 或界面里的列表确认名称",
                context={"library": str(mods[0].path.parent) if mods else ""},
            )
        raise AppError(
            ErrorCode.OVERTONE_MOD_NOT_FOUND,
            f"名称不唯一：{selector}",
            hint="写完整的相对路径（例如 character/hsin/xxx）",
            context={"matches": [mod.relative for mod in matches[:12]]},
        )

    def _rename(self, path: Path, folder: str) -> Path:
        target = path.parent / folder
        if target == path:
            return path
        if target.exists():
            raise AppError(
                ErrorCode.OVERTONE_MOD_RENAME,
                f"目标文件夹已存在：{target.name}",
                hint="先处理重复的 Mod 文件夹（合并或改名），再切换",
                context={"source": str(path), "target": str(target)},
            )
        try:
            path.rename(target)
        except OSError as exc:
            raise AppError(
                ErrorCode.OVERTONE_MOD_RENAME,
                f"重命名失败：{path.name} → {folder}",
                hint="关闭游戏后重试（Overtone/3DMigoto 可能正占用该 Mod）",
                detail=str(exc),
                context={"path": str(path)},
            ) from exc
        return target

    def apply(
        self,
        changes: list[tuple[OvertoneMod, bool]],
        raise_on_error: bool = False,
    ) -> ApplyReport:
        """Apply enabled/disabled to a batch: rename first, one profile write.

        A batch keeps going when one folder cannot be renamed and records the
        error per mod; ``set_enabled`` passes ``raise_on_error=True`` so a
        single toggle surfaces the reason to the caller/UI.
        """
        report = ApplyReport()
        if not changes:
            return report
        converted = [mod for mod, _ in changes if mod.converted]
        if converted and not self.has_profile():
            raise AppError(
                ErrorCode.OVERTONE_MOD_PROFILE,
                "没有找到 Overtone 的 overtone.profile.toml",
                hint="先用 Overtone 模式启动一次游戏，让 Overtone 建立 profile",
                context={"profile": str(self.profile)},
            )

        pending: list[tuple[OvertoneMod, bool, str, ModChange]] = []
        for mod, enabled in changes:
            change = ModChange(
                name=mod.name, relative=mod.relative, enabled=enabled
            )
            folder = (
                enabled_folder_name(mod.folder)
                if enabled
                else disabled_folder_name(mod.folder)
            )
            try:
                new_path = self._rename(mod.path, folder)
            except AppError as exc:
                if raise_on_error:
                    raise
                change.error = str(exc)
                report.changes.append(change)
                continue
            change.renamed = new_path != mod.path
            new_relative = new_path.relative_to(self.root).as_posix()
            change.relative = new_relative
            pending.append((mod, enabled, new_relative, change))

        if not pending:
            return report
        by_id = {
            mod.mod_id: (mod, enabled, relative)
            for mod, enabled, relative, _ in pending
            if mod.converted and mod.mod_id
        }

        def transform(entries: list[ProfileEntry]):
            added: list[str] = []
            removed: list[str] = []
            kept: list[ProfileEntry] = []
            seen: set[str] = set()
            for entry in entries:
                mod_id = entry.get_str("id")
                target = by_id.get(mod_id)
                if target is None:
                    kept.append(entry)
                    continue
                mod, enabled, relative = target
                if not enabled:
                    removed.append(mod.name)
                    continue
                if mod_id in seen:
                    continue
                seen.add(mod_id)
                if entry.get_str("was") != relative:
                    entry.set_str("was", relative)
                kept.append(entry)
            for mod_id, (mod, enabled, relative) in by_id.items():
                if not enabled or mod_id in seen:
                    continue
                entry = ProfileEntry()
                entry.set_str("id", mod_id)
                entry.set_str("was", relative)
                kept.append(entry)
                seen.add(mod_id)
                added.append(mod.name)
            entries[:] = kept
            return bool(added or removed), added, removed, []

        try:
            written, serial_before, serial_after, _, _, _ = self._commit(transform)
        except Exception:
            # Folder prefixes were already changed.  Put them back so a failed
            # profile write leaves the library exactly as it was.
            for mod, _enabled, relative, change in reversed(pending):
                if not change.renamed:
                    continue
                try:
                    moved = self.root / relative
                    original = moved.parent / mod.folder
                    if moved.exists() and not original.exists():
                        moved.rename(original)
                except OSError:
                    pass
            raise
        report.written = written
        report.serial_before = serial_before
        report.serial_after = serial_after
        for mod, enabled, relative, change in pending:
            change.profile_written = written and mod.converted
            if not mod.converted:
                change.skipped = "没有 overtone.mod.toml（Overtone 尚未入库）"
            report.changes.append(change)
        return report

    def set_enabled(self, selector: str, enabled: bool) -> ApplyReport:
        mods = self.scan()
        mod = self.resolve(mods, selector)
        return self.apply([(mod, enabled)], raise_on_error=True)


class OvertoneModWatcher:
    """Keep the Overtone profile in step while the folder tree changes.

    JASM's desktop overlay (Ctrl+Alt+J) toggles a mod by renaming its folder
    and then sending F10 to the foreground game.  Under Overtone, F10 reloads
    the *profile* — the rename alone changes nothing, so the tick looked like
    it did not work until the next launch.  This watcher polls the mod-root
    list once a second and rewrites ``[drawn] selected`` after a rename (or a
    new/deleted mod folder) settles.  Overtone watches the profile, so the
    change lands live without touching JASM.

    Polling rather than ``ReadDirectoryChangesW`` keeps the launcher free of
    native handles/third-party packages; a library scan is a few hundred
    directory reads.
    """

    def __init__(
        self,
        provider,
        interval: float = 1.0,
        settle: float = 0.8,
        on_report=None,
        on_error=None,
        intake=None,
        vault=None,
    ) -> None:
        self._provider = provider
        self.interval = max(0.2, float(interval))
        self.settle = max(0.0, float(settle))
        self.on_report = on_report
        self.on_error = on_error
        # Optional: describe newly installed Mods (Timbre intake) before the
        # profile sync, so a JASM drag-install lands in Overtone's Home panel
        # during a running game instead of only after the next launch.
        self.intake = intake
        # Called periodically (not only on changes) so a description created
        # by the launch intake is vaulted before JASM can wipe it.
        self.vault = vault
        self._ticks = 0
        self._snapshot: tuple[tuple[str, str], ...] | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._log = None

    # ------------------------------------------------------------ snapshots
    @staticmethod
    def _snapshot_of(
        library: OvertoneModLibrary,
    ) -> tuple[tuple[str, str, bool, int, int], ...] | None:
        try:
            if not library.root.is_dir():
                return None
            roots = iter_mod_roots(library.root)
        except OSError:
            return None
        items: list[tuple[str, str, bool, int, int]] = []
        for path in roots:
            try:
                root_mtime = path.stat().st_mtime_ns
            except OSError:
                root_mtime = 0
            meta = path / ".overtone"
            try:
                meta_mtime = meta.stat().st_mtime_ns if meta.is_dir() else 0
            except OSError:
                meta_mtime = 0
            items.append(
                (
                    str(path).lower(),
                    path.name,
                    (path / MOD_TOML).is_file(),
                    root_mtime,
                    meta_mtime,
                )
            )
        return tuple(sorted(items))

    def check(self, settle: bool = False) -> ModSyncReport | None:
        """Poll once.  Returns the sync report when a change was applied.

        A library that vanishes (drive unmounted, folder deleted mid-operation)
        yields ``None`` and never an empty-mod sync: wiping the profile because
        a scan came back empty would silently disable every mod.
        """
        try:
            library = self._provider()
        except Exception as exc:
            self._error(exc)
            return None
        if library is None or not library.has_profile():
            self._snapshot = None
            return None
        self._ticks += 1
        if self.vault is not None and self._ticks % 3 == 1:
            try:
                self.vault(library)
            except Exception as exc:
                self._error(exc)
        snapshot = self._snapshot_of(library)
        if snapshot is None:
            return None
        previous = self._snapshot
        if previous is None:
            self._snapshot = snapshot
            return None
        if snapshot == previous:
            return None
        self._snapshot = snapshot
        self._log_change(previous, snapshot)

        # Overtone writes per-Mod state (``.overtone/state.toml``,
        # ``.overtone/base/export.toml``) whenever the Home wardrobe switches
        # a part.  Those mtime bumps change neither the folder set nor a
        # description, so they must not run intake or rewrite the profile from
        # the prefixes: that disabled a Mod the moment it was worn.  item[0]
        # is the path, item[2] "has overtone.mod.toml".
        if {(item[0], item[2]) for item in snapshot} == {
            (item[0], item[2]) for item in previous
        }:
            return None

        if settle and self.settle:
            # JASM's single-select mode disables the old mod and enables the
            # new one in two renames; wait until the tree stops moving so one
            # sync sees the final state instead of a half-applied one.
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline:
                if self._stop.wait(self.settle):
                    return None
                current = self._snapshot_of(library)
                if current is None:
                    return None
                if current == snapshot:
                    break
                snapshot = current
                self._snapshot = current

        if self.intake is not None and not self._stop.is_set():
            try:
                self.intake(library)
            except Exception as exc:  # an import failure must not stop syncing
                self._error(exc)

        try:
            report = library.sync_from_prefix()
        except Exception as exc:
            self._error(exc)
            return None
        if report.written:
            self._report(report)
        return report

    # ------------------------------------------------------------ lifecycle
    def start(self) -> "OvertoneModWatcher":
        if self._thread is not None and self._thread.is_alive():
            return self
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run, name="overtone-mod-watch", daemon=True
        )
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None:
            thread.join(timeout=max(2.0, self.interval + self.settle + 1.0))
        self._thread = None

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def _run(self) -> None:
        while not self._stop.wait(self.interval):
            try:
                self.check(settle=True)
            except Exception as exc:  # never let the watcher thread die
                self._error(exc)

    # ------------------------------------------------------------ logging
    def _log_change(self, previous, snapshot) -> None:
        """Record what changed, not only that something changed."""
        logger = self._logger()
        if logger is None:
            return
        old = {item[0]: item for item in previous}
        new = {item[0]: item for item in snapshot}
        added = [new[key][1] for key in new.keys() - old.keys()]
        removed = [old[key][1] for key in old.keys() - new.keys()]
        updated = [
            new[key][1]
            for key in new.keys() & old.keys()
            if new[key] != old[key]
        ]
        try:
            logger.info(
                "Overtone Mod 监视：变化 +%d -%d ~%d%s%s%s",
                len(added),
                len(removed),
                len(updated),
                f"；新增={', '.join(added[:6])}" if added else "",
                f"；移除={', '.join(removed[:6])}" if removed else "",
                f"；变化={', '.join(updated[:6])}" if updated else "",
            )
        except Exception:
            pass

    def _logger(self):
        if self._log is None:
            try:
                from .diagnostics import get_logger

                self._log = get_logger()
            except Exception:
                self._log = False
        return self._log or None

    def _report(self, report: ModSyncReport) -> None:
        logger = self._logger()
        if logger is not None:
            try:
                logger.info("Overtone Mod 监视：%s", report.summary())
            except Exception:
                pass
        if self.on_report is not None:
            try:
                self.on_report(report)
            except Exception:
                pass

    def _error(self, exc: Exception) -> None:
        logger = self._logger()
        if logger is not None:
            try:
                logger.warning("Overtone Mod 监视失败: %s", exc)
            except Exception:
                pass
        if self.on_error is not None:
            try:
                self.on_error(exc)
            except Exception:
                pass


def start_overtone_mod_watcher(
    config=None,
    wwmi_dir: Path | str | None = None,
) -> OvertoneModWatcher:
    return OvertoneModWatcher(
        lambda: OvertoneModLibrary.discover(config, wwmi_dir=wwmi_dir)
    ).start()


def sync_overtone_mods(
    config=None,
    wwmi_dir: Path | str | None = None,
    explicit: Path | str | None = None,
) -> ModSyncReport:
    """Pre-launch sync that never raises: a missing library only skips."""
    library = OvertoneModLibrary.discover(
        config, wwmi_dir=wwmi_dir, explicit=explicit
    )
    if library is None:
        return ModSyncReport(skipped="未找到 Overtone 库目录")
    if not library.has_profile():
        return ModSyncReport(
            library=str(library.root),
            profile=str(library.profile),
            skipped="库目录里还没有 overtone.profile.toml",
        )
    try:
        return library.sync_from_prefix()
    except AppError as exc:
        return ModSyncReport(
            library=str(library.root),
            profile=str(library.profile),
            errors=[str(exc)],
        )
