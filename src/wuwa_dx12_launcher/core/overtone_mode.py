"""Overtone DX12 launch mode, replicated from Timbre 26.1224.0.

The runtime this launcher ships is the official Overtone 26.1224.0 build.
Since 26.1212 the host carries its own zh-CN locale table and the settings
table carries a matching ``translations`` block, so the overlay is localized
by ``[Overtone] Language=zh-CN`` in ``%APPDATA%\\Overtone\\settings.ini``
with no fan patch; there is no zh-CN patch for 26.1224.0.  Every pinned file
below is the official 26.1224.0 payload's own bytes.

Timbre's ``overtone-launch`` starts Wuthering Waves on DirectX 12 like this
(deployment verified against official Timbre 26.1224.0's ``deploy_runtime``
on a WuWa profile):

   ==========================  ===========================  ==============================
   payload file                deployed name                role
   ==========================  ===========================  ==============================
   ``overtone-dxgi.dll``       ``dxgi.dll``                 host: DXGI/D3D12 present hook
   ``overtone-d3d12.dll``      ``d3d12.dll``                stub: D3D12CreateDevice -> host
   ``overtone-start.dll``      ``version.dll``              start stub: loads the host at
                                                            the client's earliest DLL load
   ``dxcompiler.dll``          ``dxcompiler.dll``           DXC v1.9.2607 (pinned)
   ``overtone.settings.json``  ``overtone.settings.json``   settings table, version 3,
                                                            with zh-CN translations
   ==========================  ===========================  ==============================

Official Timbre also stages ``overtone-d3d12-runtime.dll`` and
``overtone-elevated.exe`` in its payload, but WuWa's deploy uses neither:
``version.dll`` is the profile's ``loads_at_start`` entry ("where Overtone's
start stub stands"), and ``dxgi.dll``/``d3d12.dll`` carry the runtime.

2. Start Kuro's thin wrapper ``Wuthering Waves.exe`` (not the shipping exe: a
   direct start crashed NVIDIA Optimus and some Steam installs) with
   ``-dx12 -d3d12`` and, only when the user picked an explicit tier,
   ``-krqlv=<tier>``.  ``-dx12``/``-d3d12`` come from the wuwa profile's
   ``dx12`` list; ``-krqlv`` from its ``[tier] argument``, with the first tier
   whose paks the install holds (HD first, then UHD, SD otherwise).

   ``-krqlv`` is required: with 3.8.x, dropping it leaves Kuro's wrapper with
   a suspended client (``Client.log`` 0 bytes, 0 DXGI factories, the process
   is killed 60 s later), so it is always passed.  ``overtone_follow_game_tier``
   exists only for experiments and is off by default.

   Forcing the tier makes the hotfix remount the optional resource set at
   startup; on 3.8.x the UI can then ask for atlases that are still being
   mounted (``SP_FrmBgA``), the prefab loads null and the client dies with
   ``EXCEPTION_ACCESS_VIOLATION`` in ``__LoadPrefabWithAsset_Internal``.
   ``overtone_tier_fallback`` watches the first two minutes and retries once
   on SD when that exact crash shows up in ``Client.log``.  WuWa's profile
   notes SD is the base paks alone, which every install holds, so SD is
   always an available fallback even though no ``Client/Content/SD`` folder
   exists.

3. Confirm the run from ``%LOCALAPPDATA%\\Overtone\\wuwa\\overtone.log``:

   ``=== run started 2026-11-21 00:29:29 by overtone 26.1224.0 in Wuthering
   Waves, process 35872 ===``

The payload is byte-identical to the files Overtone 26.1224.0 deploys itself.
"""

from __future__ import annotations

import atexit
import json
import os
import re
import shutil
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import psutil

from . import startup_log, update_network
from .errors import AppError, ErrorCode
from .game_log import client_log_path, detect_tier_asset_crash, read_kuro_log
from .timbre_client import (
    TimbreClient,
    TimbreCommandError,
    TimbreError,
    TimbreUnavailable,
)
from .timbre_service import TimbreService

# payload name -> (deployed name, SHA-256)
# All five files are the official Overtone 26.1224.0 payload, byte for byte;
# the official host has its own zh-CN translation table (the launcher writes
# [Overtone] Language=zh-CN).  dxcompiler.dll is Microsoft's pinned DXC.
OVERTONE_FILES: dict[str, tuple[str, str]] = {
    "overtone-dxgi.dll": (
        "dxgi.dll",
        "db6bb9664a1ea4fca9e56dc2f6d3828d9c5626d48e2f83c5be7820507c806618",
    ),
    "overtone-d3d12.dll": (
        "d3d12.dll",
        "12b698cc5abd255a1704f55a16ed00cf68b30ad9ec801838b4c537845212663e",
    ),
    "overtone-start.dll": (
        "version.dll",
        "47929ecd624c5f7fce757880e42cbcb94b8a9ba10a8d7da91fdb4cbf50be0f47",
    ),
    "dxcompiler.dll": (
        "dxcompiler.dll",
        "9a5100511e127c6a2fc78edf984f95074a76d35b90c90c4d342430a5ae160e9b",
    ),
    "overtone.settings.json": (
        "overtone.settings.json",
        "0af6bf9164aa57b06d1c4b3d73ad2ef6e3c6175e69d10bfd6e6bf270f4be3245",
    ),
}

OVERTONE_DEPLOYED = {src: dst for src, (dst, _) in OVERTONE_FILES.items()}
OVERTONE_PINS = {src: digest for src, (_, digest) in OVERTONE_FILES.items()}
OVERTONE_VERSION = "26.1224.0"

# Overtone persists the Settings page in %APPDATA%\Overtone\settings.ini under
# [Runtime.<game>] (NoProximityFade lands there when its hotkey is used).  The
# overtone.settings.json next to dxgi.dll is only the schema/defaults table and
# is not what the runtime reads.  FadeKey defaults to F7, the key the
# launcher's own F7 mod menu needs; Overtone registers it globally, blocking
# RegisterHotKey.
FADE_KEY = "FadeKey"
FADE_KEY_REPLACEMENT = "Shift+F7"
RUNTIME_SECTION = "Runtime.wuwa"

# Overtone picks its overlay language from ``[Overtone] Language=`` in
# settings.ini.  It accepts the BCP-47 codes its own locale table lists
# (en, zh-CN, ko, ja, de, fr, es); an absent key is English.  Without this the
# zh-CN build still draws its rail in English on a Chinese Windows
# ("names in English" in overtone.log), so the launcher writes it whenever the
# file is created and fills it in on an existing file that leaves it unset.
OVERTONE_LANGUAGES = {
    0x04: "zh-CN",  # Chinese (any sublanguage)
    0x11: "ja",
    0x12: "ko",
    0x07: "de",
    0x0C: "fr",
    0x0A: "es",
}


def system_overtone_language() -> str:
    """The Overtone language code for this Windows UI language, or "".

    Only the primary language ID is used: a zh-Hans/zh-Hant Windows both map
    to Overtone's single ``zh-CN`` entry.
    """
    try:
        import ctypes

        langid = int(ctypes.windll.kernel32.GetUserDefaultUILanguage()) & 0xFFFF
    except Exception:
        return ""
    return OVERTONE_LANGUAGES.get(langid & 0x3FF, "")


def overtone_settings_ini() -> Path | None:
    appdata = os.environ.get("APPDATA")
    if not appdata:
        return None
    return Path(appdata) / "Overtone" / "settings.ini"


def _write_ini(target: Path, lines: list[str], newline: str) -> None:
    payload = newline.join(lines) + newline
    handle = tempfile.NamedTemporaryFile(
        "w",
        encoding="utf-8",
        newline="",
        dir=str(target.parent),
        prefix=f".{target.name}-",
        suffix=".tmp",
        delete=False,
    )
    temp_path = Path(handle.name)
    try:
        with handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, target)
    finally:
        if temp_path.exists():
            try:
                temp_path.unlink()
            except OSError:
                pass


def ensure_fade_key_free(
    path: Path | str | None = None,
    replacement: str = FADE_KEY_REPLACEMENT,
) -> tuple[str, str]:
    """Move Overtone's Close-up fade off F7 in its runtime settings.

    Overtone reads ``[Runtime.wuwa]`` from ``%APPDATA%\\Overtone\\settings.ini``
    at startup.  Only a stock ``F7``/``VK_F7`` is rewritten; a user-chosen key
    is left alone.  Other lines, sections and the file's CRLF style survive.
    Returns ``(old, new)``.
    """
    target = Path(path) if path else overtone_settings_ini()
    if target is None or not target.is_file():
        return ("", "")
    try:
        # newline="" keeps the file's CRLF so the rewrite does not turn the
        # whole settings.ini into LF.
        with target.open("r", encoding="utf-8-sig", newline="") as handle:
            text = handle.read()
    except (OSError, UnicodeDecodeError):
        return ("", "")
    newline = "\r\n" if "\r\n" in text else "\n"
    lines = text.splitlines()
    section = ""
    for index, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            section = stripped[1:-1].strip()
            continue
        if section.lower() != RUNTIME_SECTION.lower():
            continue
        key, sep, value = stripped.partition("=")
        if not sep or key.strip().lower() != FADE_KEY.lower():
            continue
        current = value.strip().strip("\"'")
        if current and current.lower() not in {"f7", "vk_f7"}:
            return (current, current)
        indent = line[: len(line) - len(line.lstrip())]
        lines[index] = f"{indent}{FADE_KEY}={replacement}"
        _write_ini(target, lines, newline)
        return (current or "F7", replacement)

    # No FadeKey line: add it just inside [Runtime.wuwa], or add the section.
    out: list[str] = []
    inserted = False
    for line in lines:
        out.append(line)
        if (
            not inserted
            and line.strip().lower() == f"[{RUNTIME_SECTION.lower()}]"
        ):
            out.append(f"{FADE_KEY}={replacement}")
            inserted = True
    if not inserted:
        if out and out[-1].strip():
            out.append("")
        out.append(f"[{RUNTIME_SECTION}]")
        out.append(f"{FADE_KEY}={replacement}")
    _write_ini(target, out, newline)
    return ("F7", replacement)


# Overtone's own overlay key lives in %APPDATA%\Overtone\settings.ini
# [Runtime.wuwa] OverlayKey (names as Overtone prints them: Home, F8,
# Ctrl+Home).  It is separate from ReShade's [INPUT] KeyOverlay used by the
# DLSS 5 NR panel.
OVERTONE_OVERLAY_CHOICES: tuple[tuple[str, str], ...] = (
    ("Home（默认）", "Home"),
    ("Insert", "Insert"),
    ("Delete", "Delete"),
    ("End", "End"),
    ("PageUp", "PageUp"),
    ("PageDown", "PageDown"),
    ("F8", "F8"),
    ("F9", "F9"),
    ("F10", "F10"),
    ("Ctrl + Home", "Ctrl+Home"),
    ("Ctrl + Insert", "Ctrl+Insert"),
    ("Ctrl + End", "Ctrl+End"),
)
OVERTONE_OVERLAY_DEFAULT = "Home"
_OVERTONE_OVERLAY_ALLOWED = {code for _label, code in OVERTONE_OVERLAY_CHOICES}
_OVERTONE_OVERLAY_LABELS = {
    code: label for label, code in OVERTONE_OVERLAY_CHOICES
}


def normalize_overtone_overlay(value: object) -> str:
    text = str(value or "").strip()
    if text in _OVERTONE_OVERLAY_ALLOWED:
        return text
    lowered = text.lower()
    for code in _OVERTONE_OVERLAY_ALLOWED:
        if code.lower() == lowered:
            return code
    return OVERTONE_OVERLAY_DEFAULT


def overtone_overlay_label(value: object) -> str:
    text = str(value or "").strip()
    code = normalize_overtone_overlay(text)
    if text and text.lower() not in {c.lower() for c in _OVERTONE_OVERLAY_ALLOWED}:
        return text
    return _OVERTONE_OVERLAY_LABELS.get(code, OVERTONE_OVERLAY_DEFAULT).replace(
        "（默认）", ""
    )


def read_overtone_overlay_key(path: Path | str | None = None) -> str:
    target = Path(path) if path else overtone_settings_ini()
    if target is None or not target.is_file():
        return OVERTONE_OVERLAY_DEFAULT
    try:
        with target.open("r", encoding="utf-8-sig", newline="") as handle:
            lines = handle.read().splitlines()
    except (OSError, UnicodeDecodeError):
        return OVERTONE_OVERLAY_DEFAULT
    return _ini_get(lines, RUNTIME_SECTION, "OverlayKey") or OVERTONE_OVERLAY_DEFAULT


def set_overtone_overlay_key(
    value: object, path: Path | str | None = None
) -> bool:
    """Write ``[Runtime.wuwa] OverlayKey`` into Overtone's settings.ini."""
    code = normalize_overtone_overlay(value)
    target = Path(path) if path else overtone_settings_ini()
    if target is None:
        return False
    try:
        if target.is_file():
            with target.open("r", encoding="utf-8-sig", newline="") as handle:
                text = handle.read()
            newline = "\r\n" if "\r\n" in text else "\n"
            lines = text.splitlines()
        else:
            newline = "\r\n"
            lines = [
                "[Overtone]",
                "Settings=3",
                "Defaults=4",
                "",
                "[Game.wuwa]",
                "",
                "[Runtime.wuwa]",
            ]
        changed = _ini_set(lines, RUNTIME_SECTION, "OverlayKey", code)
        if changed or not target.is_file():
            target.parent.mkdir(parents=True, exist_ok=True)
            _write_ini(target, lines, newline)
        if changed:
            startup_log.log(
                f"overtone: 已设置衣柜快捷键 OverlayKey={code} ({target})"
            )
        return changed
    except (OSError, UnicodeDecodeError) as exc:
        startup_log.log(f"overtone: 写入 OverlayKey 失败: {exc}", "WARNING")
        raise

def _ini_section(lines: list[str], section: str) -> tuple[int, int] | None:
    """(header index, exclusive end) for *section*, or None."""
    header = None
    for index, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            if header is not None:
                return header, index
            if stripped[1:-1].strip().lower() == section.lower():
                header = index
    if header is not None:
        return header, len(lines)
    return None


def _ini_get(lines: list[str], section: str, key: str) -> str:
    span = _ini_section(lines, section)
    if span is None:
        return ""
    for line in lines[span[0] + 1 : span[1]]:
        name, sep, value = line.strip().partition("=")
        if sep and name.strip().lower() == key.lower():
            return value.strip().strip("\"'")
    return ""


def _ini_set(lines: list[str], section: str, key: str, value: str) -> bool:
    span = _ini_section(lines, section)
    if span is None:
        if lines and lines[-1].strip():
            lines.append("")
        lines.append(f"[{section}]")
        lines.append(f"{key}={value}")
        return True
    for index in range(span[0] + 1, span[1]):
        name, sep, _old = lines[index].strip().partition("=")
        if sep and name.strip().lower() == key.lower():
            replacement = f"{key}={value}"
            if lines[index].strip() == replacement:
                return False
            lines[index] = replacement
            return True
    lines.insert(span[0] + 1, f"{key}={value}")
    return True


def _same_path(left: Path, right: Path) -> bool:
    try:
        return os.path.normcase(str(left.resolve())) == os.path.normcase(
            str(right.resolve())
        )
    except OSError:
        return False


def _install_needs_sync(lines: list[str], install_dir: Path) -> bool:
    """True when ``[Game.wuwa] Install`` is empty or points at a stale path."""
    try:
        if not Path(install_dir).is_dir():
            return False
    except OSError:
        return False
    current = _ini_get(lines, "Game.wuwa", "Install")
    if not current:
        return True
    try:
        current_path = Path(os.path.expandvars(current))
    except Exception:
        return True
    return not _same_path(current_path, Path(install_dir))


def ensure_overtone_install(
    install_dir: Path | str, *, path: Path | str | None = None
) -> bool:
    """Keep Overtone's ``[Game.wuwa] Install`` pointed at the launcher's game.

    Overtone/Timbre can keep an old install path after the game is moved or
    reinstalled; ``deploy_runtime`` then fails with ``no Wuthering Waves
    install is set``.  Only an existing settings.ini is patched; other keys,
    sections and CRLF/LF line endings are preserved.  Returns True if written.
    """
    target = Path(path) if path else overtone_settings_ini()
    if target is None or not target.is_file():
        return False
    install = Path(install_dir)
    if not install.is_dir():
        return False
    try:
        with target.open("r", encoding="utf-8-sig", newline="") as handle:
            text = handle.read()
    except (OSError, UnicodeDecodeError):
        return False
    newline = "\r\n" if "\r\n" in text else "\n"
    lines = text.splitlines()
    if not _install_needs_sync(lines, install):
        return False
    if not _ini_set(lines, "Game.wuwa", "Install", str(install)):
        return False
    try:
        _write_ini(target, lines, newline)
    except OSError:
        return False
    return True


def ensure_overtone_library(
    mods_dir: Path | str,
    install_dir: Path | str,
    managed_mods: Path | str | list[Path | str] | tuple[Path | str, ...] | None = None,
    *,
    official: bool = False,
) -> dict[str, object]:
    """Point the Overtone runtime at the user's real Mods folder.

    Timbre normally writes ``%APPDATA%\\Overtone\\settings.ini`` and the
    library profile.  A clean PC that only has this launcher has neither, so
    Overtone starts with no library and draws nothing; this creates them
    without overwriting a Timbre-managed library.  ``mods_dir`` should be
    JASM's configured Mods folder when JASM is installed: the launcher's
    portable copy only receives a one-time bootstrap import, so pointing
    Overtone at the copy made later JASM installs invisible.  A previous
    library that is exactly ``managed_mods`` (the launcher's copy) is moved to
    ``mods_dir``; any other valid library is left alone.  It cannot describe
    mods — that is Timbre's intake — so ``described == 0`` is reported.
    """
    from .overtone_mods import iter_mod_roots, MOD_TOML

    mods = Path(mods_dir)
    mods.mkdir(parents=True, exist_ok=True)
    info: dict[str, object] = {
        "settings": "",
        "library": str(mods),
        "created_settings": False,
        "created_profile": False,
        "language": "",
        "total": 0,
        "described": 0,
        "note": "",
    }
    ini = overtone_settings_ini()
    if ini is None:
        info["note"] = "APPDATA 不可用，无法写 Overtone settings.ini"
        return info
    info["settings"] = str(ini)
    language = system_overtone_language()
    info["language"] = language
    language_line = f"Language={language}\r\n" if language else ""

    if not ini.is_file():
        text = (
            f"[Overtone]\r\nSettings=2\r\nDefaults=2\r\n{language_line}\r\n"
            "[Game.wuwa]\r\n"
            f"Library={mods}\r\n"
            f"Install={Path(install_dir)}\r\n"
            "Organize=1\r\n\r\n"
            "[Runtime.wuwa]\r\n"
        )
        try:
            ini.parent.mkdir(parents=True, exist_ok=True)
            ini.write_text(text, encoding="utf-8", newline="")
            info["created_settings"] = True
        except OSError as exc:
            info["note"] = f"写 settings.ini 失败：{exc}"
            return info
    else:
        try:
            with ini.open("r", encoding="utf-8-sig", newline="") as handle:
                text = handle.read()
        except (OSError, UnicodeDecodeError) as exc:
            info["note"] = f"读 settings.ini 失败：{exc}"
            return info
        newline = "\r\n" if "\r\n" in text else "\n"
        lines = text.splitlines()
        changed = False
        if _ini_section(lines, "Overtone") is None:
            lines[0:0] = ["[Overtone]", "Settings=2", "Defaults=2", ""]
            changed = True
        if language and not _ini_get(lines, "Overtone", "Language"):
            changed |= _ini_set(lines, "Overtone", "Language", language)
        current = _ini_get(lines, "Game.wuwa", "Library")
        current_path = Path(os.path.expandvars(current)) if current else None
        if isinstance(managed_mods, (list, tuple, set)):
            managed_paths = [Path(item) for item in managed_mods if item]
        elif managed_mods:
            managed_paths = [Path(managed_mods)]
        else:
            managed_paths = []
        if current_path is None or not current_path.is_dir():
            changed |= _ini_set(lines, "Game.wuwa", "Library", str(mods))
        elif (
            managed_paths
            and any(_same_path(current_path, item) for item in managed_paths)
            and not _same_path(current_path, mods)
        ):
            # The library is the launcher's one-time bootstrap copy; JASM's
            # own folder is where new installs and toggles happen.
            changed |= _ini_set(lines, "Game.wuwa", "Library", str(mods))
        if not _ini_get(lines, "Game.wuwa", "Install"):
            changed |= _ini_set(
                lines, "Game.wuwa", "Install", str(Path(install_dir))
            )
        elif _install_needs_sync(lines, Path(install_dir)):
            changed |= _ini_set(
                lines, "Game.wuwa", "Install", str(Path(install_dir))
            )
        if not _ini_get(lines, "Game.wuwa", "Organize"):
            changed |= _ini_set(lines, "Game.wuwa", "Organize", "1")
        if changed:
            try:
                _write_ini(ini, lines, newline)
            except OSError as exc:
                info["note"] = f"写 settings.ini 失败：{exc}"
                return info

    effective = mods
    try:
        with ini.open("r", encoding="utf-8-sig", newline="") as handle:
            final_lines = handle.read().splitlines()
        value = _ini_get(final_lines, "Game.wuwa", "Library")
        if value:
            candidate = Path(os.path.expandvars(value))
            if candidate.is_dir():
                effective = candidate
    except (OSError, UnicodeDecodeError):
        pass
    try:
        effective.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        info["note"] = f"库目录不可用：{effective}（{exc}）"
        return info
    info["library"] = str(effective)

    profile = effective / "overtone.profile.toml"
    if not profile.is_file():
        try:
            profile.write_text(
                "# Which mods Overtone draws, and the presets kept for this "
                "library. Safe to edit.\n"
                "# Deleted, it comes back from its newest copy in "
                ".overtone/backups/, or draws nothing.\n"
                "version = 2\n"
                "serial  = 0\n\n"
                "[drawn]\n"
                "selected = []\n",
                encoding="utf-8",
            )
            info["created_profile"] = True
        except OSError as exc:
            info["note"] = f"写 overtone.profile.toml 失败：{exc}"
            return info

    roots = iter_mod_roots(effective)
    from .overtone_import import description_is_current

    if official:
        # The official Timbre writes descriptions in its own generation; a
        # present overtone.mod.toml is the only thing the launcher can (and
        # should) check.
        described = sum(1 for path in roots if (path / MOD_TOML).is_file())
    else:
        described = sum(1 for path in roots if description_is_current(path))
    info["total"] = len(roots)
    info["described"] = described
    if not roots:
        info["note"] = "Overtone 库里没有 Mod：把 Mod 放进 WWMI\\Mods 后再试"
    elif official:
        info["note"] = (
            f"官方托管模式：{described}/{len(roots)} 个 Mod 已有描述，"
            "描述与运行时由官方 Timbre 维护"
        )
    elif described == 0:
        info["note"] = (
            f"Overtone 库有 {len(roots)} 个 Mod，但没有一个已描述；"
            "需要 Timbre 导入（Mod 管理 → Timbre 导入），"
            "否则 Overtone 不会画任何 Mod"
        )
    elif described < len(roots):
        info["note"] = (
            f"{len(roots)} 个 Mod 中 {described} 个已描述；"
            "其余是前置/未入库，Overtone 不会列出"
        )
    return info


def _validate_library_location(mods: Path, install: Path | str | None) -> None:
    root = mods.resolve()
    protected = [Path(install)] if install else []
    if appdata := os.environ.get("APPDATA"):
        protected.extend(Path(appdata) / name for name in ("com.timbre.app", "Overtone"))
    for folder in protected:
        other = folder.resolve()
        if root.is_relative_to(other) or other.is_relative_to(root):
            raise AppError(
                ErrorCode.OVERTONE_MOD_PROFILE,
                f"Mod 库与游戏或组件数据目录重叠：{root}",
                context={"choose_library": True},
                hint="请将 Mods 复制到独立目录，再选择复制后的文件夹。",
            )


def set_overtone_library(
    mods_dir: Path | str,
    install_dir: Path | str | None = None,
    service: TimbreService | None = None,
) -> dict[str, object]:
    """Switch the Overtone/Timbre Mod library to *mods_dir*.

    Writes ``[Game.wuwa] Library`` in
    ``%APPDATA%\\Overtone\\settings.ini``
    (unlike ``ensure_overtone_library`` this replaces an existing path),
    creates a minimal ``overtone.profile.toml`` when the new folder has none,
    and updates Timbre's ``games/wuwa/config.json`` ``mods_root``.  With a
    running native :class:`TimbreService` the hidden backend is asked to stop
    so the next IPC call starts it with the new library.
    """
    mods = Path(mods_dir)
    _validate_library_location(mods, install_dir)
    try:
        mods.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise AppError(
            ErrorCode.OVERTONE_MOD_PROFILE,
            f"无法创建 Mod 库目录：{mods}",
            hint="选择有写入权限的文件夹",
            detail=str(exc),
        ) from exc
    info: dict[str, object] = {
        "library": str(mods),
        "settings": "",
        "profile_created": False,
        "timbre_config": "",
    }
    ini = overtone_settings_ini()
    if ini is not None:
        info["settings"] = str(ini)
        try:
            if ini.is_file():
                with ini.open("r", encoding="utf-8-sig", newline="") as handle:
                    text = handle.read()
                newline = "\r\n" if "\r\n" in text else "\n"
                lines = text.splitlines()
            else:
                newline = "\r\n"
                lines = [
                    "[Overtone]",
                    "Settings=3",
                    "Defaults=4",
                    "",
                    "[Game.wuwa]",
                    "",
                    "[Runtime.wuwa]",
                ]
            changed = False
            if _ini_section(lines, "Overtone") is None:
                lines[0:0] = ["[Overtone]", "Settings=3", "Defaults=4", ""]
                changed = True
            changed |= _ini_set(lines, "Game.wuwa", "Library", str(mods))
            if install_dir and not _ini_get(lines, "Game.wuwa", "Install"):
                changed |= _ini_set(
                    lines, "Game.wuwa", "Install", str(Path(install_dir))
                )
            if not _ini_get(lines, "Game.wuwa", "Organize"):
                changed |= _ini_set(lines, "Game.wuwa", "Organize", "1")
            if changed or not ini.is_file():
                ini.parent.mkdir(parents=True, exist_ok=True)
                _write_ini(ini, lines, newline)
        except (OSError, UnicodeDecodeError) as exc:
            raise AppError(
                ErrorCode.OVERTONE_MOD_PROFILE,
                "写入 Overtone settings.ini 失败",
                hint="检查 %APPDATA%\\Overtone 的写入权限",
                detail=str(exc),
            ) from exc
    else:
        info["note"] = "APPDATA 不可用，未更新 Overtone settings.ini"

    profile = mods / "overtone.profile.toml"
    if not profile.is_file():
        try:
            profile.write_text(
                "# Which mods Overtone draws, and the presets kept for this "
                "library. Safe to edit.\n"
                "# Deleted, it comes back from its newest copy in "
                ".overtone/backups/, or draws nothing.\n"
                "version = 2\n"
                "serial  = 0\n\n"
                "[drawn]\n"
                "selected = []\n",
                encoding="utf-8",
            )
            info["profile_created"] = True
        except OSError as exc:
            raise AppError(
                ErrorCode.OVERTONE_MOD_PROFILE,
                "创建 overtone.profile.toml 失败",
                hint="检查 Mod 库目录的写入权限",
                detail=str(exc),
            ) from exc

    try:
        if service is not None:
            service.set_library(mods)
            info["timbre_config"] = "native-service-restarted"
        else:
            appdata = os.environ.get("APPDATA", "")
            if appdata:
                from .timbre_client import _atomic_write_text

                config_path = (
                    Path(appdata)
                    / "com.timbre.app"
                    / "games"
                    / "wuwa"
                    / "config.json"
                )
                if config_path.is_file():
                    try:
                        data = json.loads(
                            config_path.read_text(encoding="utf-8-sig")
                        )
                    except (OSError, ValueError):
                        data = {}
                    if not isinstance(data, dict):
                        data = {}
                    data["mods_root"] = str(mods)
                    data.setdefault("archive_folder", None)
                    data.setdefault("enable_on_import", True)
                    _atomic_write_text(
                        config_path,
                        json.dumps(data, ensure_ascii=False, indent=2),
                    )
                    info["timbre_config"] = str(config_path)
    except Exception as exc:  # noqa: BLE001
        raise AppError(
            ErrorCode.OVERTONE_MOD_PROFILE,
            "切换 Timbre 库目录失败",
            hint="关闭游戏后重试；必要时重启启动器",
            detail=f"{type(exc).__name__}: {exc}",
        ) from exc
    startup_log.log(
        f"overtone: Mod 库目录已切换为 {mods} "
        f"settings={info.get('settings') or '-'} "
        f"profile_created={info.get('profile_created')} "
        f"timbre={info.get('timbre_config') or '-'}"
    )
    return info


# Files Overtone owns inside Win64; they must not be treated as a DX11 proxy.
OVERTONE_WIN64_FILES = tuple(OVERTONE_DEPLOYED.values())

# ReShade / WWMI-DX12 files that would sit in front of Overtone if left behind.
RESHADE_CHAIN_FILES = [
    "ReShade.ini",
    "ReShade.log",
    "ReShadePreset.ini",
    "reshade-shaders",
    "wwmi_dx12.addon64",
    "wwmi_dx12",
    "wwmi_dx12.ini",
    "wwmi_dx12.ini.seed",
    "wwmi_dx12_README.md",
    "wwmi_dx12_addon.log",
    "wwmi_dx12_addon.prev.log",
    "wwmi_dx12_crash.log",
    "licenses",
]

TIERS = ("uhd", "hd", "sd")


def _tier_states(probe) -> dict[str, str]:
    rows = probe.get("tiers") if isinstance(probe, dict) else None
    return {
        str(row["tier"]).lower(): str(row.get("has") or "").lower()
        for row in (rows if isinstance(rows, list) else [])
        if isinstance(row, dict) and str(row.get("tier")).lower() in TIERS
    }


def _ready_alternative(probe, rejected: str) -> str:
    states = _tier_states(probe)
    chosen = str(probe.get("chosen") or "").lower() if isinstance(probe, dict) else ""
    for candidate in (chosen, "hd", "sd", "uhd"):
        if candidate != rejected and states.get(candidate) == "ready":
            return candidate
    return ""
RUN_LINE = re.compile(
    r"^=== run started (?P<started>[^=]+?) by overtone (?P<version>\S+) "
    r"in (?P<game>[^,]+), process (?P<pid>\d+) ===$",
    re.MULTILINE,
)


_HASH_CACHE: dict[tuple[str, int, int], str] = {}


def sha256_file(path: Path | str) -> str:
    """SHA-256 with an mtime/size cache: Overtone files are 36/28 MiB and are
    compared on every status/detect call."""
    import hashlib

    target = Path(path)
    try:
        stat = target.stat()
        key = (str(target).lower(), stat.st_mtime_ns, stat.st_size)
    except OSError:
        key = None
    if key is not None and key in _HASH_CACHE:
        return _HASH_CACHE[key]
    digest = hashlib.sha256()
    with target.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    value = digest.hexdigest()
    if key is not None:
        _HASH_CACHE[key] = value
    return value


def default_payload_dirs(bundled: Path | None = None) -> list[Path]:
    """Where an Overtone payload is looked for, in Timbre's own order."""
    candidates: list[Path] = []
    if bundled is not None:
        candidates.append(Path(bundled))
    appdata = os.environ.get("APPDATA")
    if appdata:
        candidates.append(Path(appdata) / "Overtone" / "payload")
    return candidates


def find_payload_dir(explicit: Path | str | None = None, bundled: Path | None = None) -> Path:
    if explicit:
        path = Path(explicit)
        if path.is_dir():
            return path
        raise AppError(
            ErrorCode.OVERTONE_PAYLOAD_MISSING,
            f"指定的 Overtone payload 不存在：{path}",
            hint="指向包含 overtone-dxgi.dll / overtone-d3d12.dll 的目录",
            context={"path": str(path)},
        )
    for candidate in default_payload_dirs(bundled):
        if candidate.is_dir() and any(
            (candidate / name).is_file() for name in OVERTONE_FILES
        ):
            return candidate
    raise AppError(
        ErrorCode.OVERTONE_PAYLOAD_MISSING,
        "未找到 Overtone payload",
        hint=(
            "先运行一次 Timbre（Overtone 会落在 %APPDATA%\\Overtone\\payload），"
            "或在设置里指定 payload 目录"
        ),
        context={"searched": [str(p) for p in default_payload_dirs(bundled)]},
    )


def verify_payload(
    payload: Path | str,
    allow_drift: bool = False,
) -> dict[str, str]:
    """Check a payload directory against the pinned Overtone build hashes."""
    root = Path(payload)
    hashes: dict[str, str] = {}
    problems: list[str] = []
    for name, (_, expected) in OVERTONE_FILES.items():
        source = root / name
        if not source.is_file():
            problems.append(f"缺少 {name}")
            continue
        actual = sha256_file(source)
        hashes[name] = actual
        if actual.lower() != expected.lower() and not allow_drift:
            problems.append(f"{name} SHA-256 不匹配：{actual} != {expected}")
    if problems:
        raise AppError(
            ErrorCode.OVERTONE_PAYLOAD_MISSING,
            "Overtone payload 校验失败",
            hint=f"换成与 Overtone {OVERTONE_VERSION} 一致的 payload，或允许版本漂移",
            detail="; ".join(problems),
            context={"payload": str(root)},
        )
    return hashes


_HOST_MARKERS = (b"by overtone", b"overtone.log")
_HOST_CACHE: dict[tuple[str, int, int], bool] = {}
_RUNTIME_VERSION_RE = re.compile(rb"(2\d\.\d{4}\.\d{1,3})\x00")
_RUNTIME_VERSION_CACHE: dict[tuple[str, int, int], str] = {}


def runtime_version(path: Path | str | None) -> str:
    """The build number embedded in an Overtone host (e.g. ``26.1201``)."""
    if path is None:
        return ""
    target = Path(path)
    try:
        stat = target.stat()
    except OSError:
        return ""
    key = (str(target).lower(), stat.st_mtime_ns, stat.st_size)
    cached = _RUNTIME_VERSION_CACHE.get(key)
    if cached is not None:
        return cached
    found = ""
    tail = b""
    try:
        with target.open("rb") as handle:
            while True:
                chunk = handle.read(4 * 1024 * 1024)
                if not chunk:
                    break
                data = tail + chunk
                match = _RUNTIME_VERSION_RE.search(data)
                if match:
                    found = match.group(1).decode("ascii", "replace")
                    break
                tail = data[-64:]
    except OSError:
        return ""
    if len(_RUNTIME_VERSION_CACHE) > 64:
        _RUNTIME_VERSION_CACHE.clear()
    _RUNTIME_VERSION_CACHE[key] = found
    return found


def _overtone_host_bytes(path: Path) -> bool:
    """Version-independent Overtone host detection by embedded markers.

    Follow-official deploys whatever payload the official Timbre staged, so
    the SHA-256 pins no longer identify ``dxgi.dll``/``d3d12.dll``.  Both
    generations carry the runtime's own log lines; requiring both markers
    keeps a random DXGI proxy from being mistaken for Overtone.
    """
    try:
        stat = path.stat()
    except OSError:
        return False
    key = (str(path).lower(), stat.st_mtime_ns, stat.st_size)
    cached = _HOST_CACHE.get(key)
    if cached is not None:
        return cached
    found = [False, False]
    tail = b""
    try:
        with path.open("rb") as handle:
            while True:
                chunk = handle.read(4 * 1024 * 1024)
                if not chunk:
                    break
                data = tail + chunk
                for index, marker in enumerate(_HOST_MARKERS):
                    if not found[index] and marker in data:
                        found[index] = True
                if all(found):
                    break
                tail = data[-64:]
    except OSError:
        return False
    value = all(found)
    if len(_HOST_CACHE) > 64:
        _HOST_CACHE.clear()
    _HOST_CACHE[key] = value
    return value


_START_STUB_MARKER = b"OvertoneStartStub"


def _overtone_start_bytes(path: Path) -> bool:
    """True when *path* is Overtone's start stub (deployed as ``version.dll``).

    The stub carries no log strings, so the host marker check does not fit;
    its export ``OvertoneStartStub`` is the version-independent marker.
    """
    tail = b""
    try:
        with path.open("rb") as handle:
            while True:
                chunk = handle.read(1024 * 1024)
                if not chunk:
                    return False
                data = tail + chunk
                if _START_STUB_MARKER in data:
                    return True
                tail = data[-32:]
    except OSError:
        return False


def is_overtone_file(name: str, path: Path | str | None) -> bool:
    """True when *path* is an Overtone file this launcher recognizes.

    The pinned hash is the strict test; in follow-official mode the deployed
    host has a newer hash, so the host DLLs also pass the embedded-marker
    check.  ``dxcompiler.dll`` and ``overtone.settings.json`` keep their exact
    pin (the compiler hash is Microsoft's own published release).
    """
    if path is None:
        return False
    target = Path(path)
    if not target.is_file() or name not in OVERTONE_PINS:
        return False
    try:
        if sha256_file(target).lower() == OVERTONE_PINS[name].lower():
            return True
    except OSError:
        return False
    if name == "overtone-start.dll":
        return _overtone_start_bytes(target)
    if name.startswith("overtone-"):
        return _overtone_host_bytes(target)
    return False


def is_overtone_dxgi(path: Path | str | None) -> bool:
    return is_overtone_file("overtone-dxgi.dll", path)


def is_overtone_d3d12_runtime(path: Path | str | None) -> bool:
    """True when *path* is Overtone 26.1231+'s full ``d3d12.dll`` runtime.

    The previous generation deployed a tiny 40 KiB ``overtone-d3d12.dll``
    stub; the new release ships a 75 MiB runtime (``overtone-d3d12-runtime``)
    as ``d3d12.dll``.  Host markers distinguish the runtime from the old stub
    (whose pinned hash is in ``OVERTONE_PINS``).
    """
    if path is None:
        return False
    target = Path(path)
    if not target.is_file():
        return False
    try:
        if (
            sha256_file(target).lower()
            == OVERTONE_PINS["overtone-d3d12.dll"].lower()
        ):
            return False
    except OSError:
        return False
    return _overtone_host_bytes(target)


def detect_installed_tier(game) -> str:
    """The first tier whose paks the install holds: HD, then UHD, else SD."""
    content = Path(getattr(game, "content_dir", Path(game.root) / "Client" / "Content"))
    if (content / "HD").is_dir():
        return "hd"
    if (content / "UHD").is_dir():
        return "uhd"
    return "sd"


def build_overtone_args(
    tier: str, extra_args: str = "", follow_game: bool = False
) -> list[str]:
    """命令行参数。

    ``follow_game=True`` 时不写 ``-krqlv``，让游戏沿用自己保存的档位——官方
    启动器就是这样，也不会触发整套可选资源包在启动中途重挂载。
    """
    from .launcher import split_extra_args

    normalized = (tier or "").lower().strip()
    if normalized not in TIERS:
        raise AppError(
            ErrorCode.TIER_NOT_INSTALLED,
            f"未知画质档位：{tier}",
            hint="选择 UHD、HD 或 SD",
        )
    tokens = split_extra_args(extra_args)
    filtered = [
        token
        for token in tokens
        if not re.match(
            r"^-(?:dx11|dx12|d3d11|d3d12|krqlv)(?:=|$)", token, re.IGNORECASE
        )
    ]
    arguments = ["-dx12", "-d3d12"]
    if not follow_game:
        arguments.append(f"-krqlv={normalized}")
    return [*arguments, *filtered]


def tier_fallback_plan(
    current: str, installed: set[str] | None = None
) -> list[tuple[str, bool]]:
    """崩溃后只回退到 SD：它没有 HD 覆盖包，不会在 UI 初始化时重挂载。

    WuWa 的 profile 写明 SD 就是所有安装都有的基础包（``SD is the base
    paks alone, which every install holds``），不存在 ``Client/Content/SD``
    目录，所以 SD 永远可用：只有当前已经是 SD 时才没有可回退的档位。
    ``installed`` 保留给调用方传目录探测结果，但不再用来否决 SD。
    """
    current = (current or "").lower().strip()
    if current == "sd":
        return []
    return [("sd", False)]


def overtone_log_path() -> Path | None:
    local = os.environ.get("LOCALAPPDATA")
    if not local:
        return None
    return Path(local) / "Overtone" / "wuwa" / "overtone.log"


_DXGI_RUNS_LINE = re.compile(
    r"^(?P<dxgi>\S+)[ 	]+(?P<state>handed|presented|ended)[ 	]+"
    r"(?P<run>\S+)(?P<rest>.*)$"
)


def _dxgi_run_pid_is_game(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        process = psutil.Process(pid)
        if not process.is_running():
            return False
        name = (process.name() or "").lower()
    except psutil.NoSuchProcess:
        return False
    except (psutil.Error, OSError):
        # Cannot inspect the process: keep the record rather than deleting a
        # live run.
        return True
    return name in _GAME_PROCESS_NAMES


def clear_stale_dxgi_run_records(
    localappdata: Path | str | None = None,
) -> int:
    """Drop unfinished ``%LOCALAPPDATA%\\Overtone\\dxgi-runs.txt`` runs.

    Overtone 26.1231 writes a ``handed`` line for every Windows dxgi build it
    hands a D3D12 queue, then ``presented``/``ended`` once the run is healthy.
    If the game is killed/crashes before either marker, the next launch sees
    that dxgi build as having "stopped a run" and stands down entirely
    (``mods cannot draw: Windows' dxgi.dll stopped a run on this machine``),
    which disables mods and the wardrobe panel while ReShade/DLSS5 still
    works.  Deleting the record is Overtone's documented reset.  We only drop
    runs whose game process is gone and that never reached ``presented`` or
    ``ended``, leaving healthy and active runs untouched.

    Returns the number of stale run entries removed.
    """
    base = (
        Path(localappdata)
        if localappdata is not None
        else Path(os.environ.get("LOCALAPPDATA") or "")
    )
    if not str(base) or str(base) == ".":
        return 0
    path = base / "Overtone" / "dxgi-runs.txt"
    if not path.is_file():
        return 0
    try:
        raw = path.read_bytes()
        text = raw.decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return 0
    lines = text.splitlines(keepends=True)
    states: dict[str, set[str]] = {}
    run_pids: dict[str, int] = {}
    for line in lines:
        match = _DXGI_RUNS_LINE.match(line.rstrip())
        if not match:
            continue
        run = match.group("run")
        states.setdefault(run, set()).add(match.group("state"))
        if match.group("state") == "handed":
            try:
                run_pids[run] = int(run.split(".", 1)[0])
            except (ValueError, IndexError):
                continue
    stale: set[str] = set()
    for run, seen in states.items():
        if "handed" not in seen:
            continue
        if "presented" in seen or "ended" in seen:
            continue
        if not _dxgi_run_pid_is_game(run_pids.get(run, 0)):
            stale.add(run)
    if not stale:
        return 0
    kept: list[str] = []
    for line in lines:
        match = _DXGI_RUNS_LINE.match(line.rstrip())
        if match and match.group("run") in stale:
            continue
        kept.append(line)
    try:
        temp = path.with_name(path.name + ".tmp")
        temp.write_bytes("".join(kept).encode("utf-8"))
        os.replace(temp, path)
    except OSError:
        try:
            temp.unlink()
        except OSError:
            pass
        return 0
    startup_log.log(
        "overtone: 清理残留 dxgi-runs 记录 "
        f"file={path} runs={len(stale)}"
    )
    return len(stale)


def read_new_log(path: Path | None, offset: int) -> tuple[str, int]:
    if path is None or not path.is_file():
        return "", offset
    try:
        size = path.stat().st_size
        start = offset if size >= offset else 0
        with path.open("r", encoding="utf-8", errors="ignore") as handle:
            handle.seek(start)
            text = handle.read()
        return text, size
    except OSError:
        return "", offset


def parse_run_line(text: str) -> dict[str, str] | None:
    matches = list(RUN_LINE.finditer(text))
    if not matches:
        return None
    last = matches[-1]
    return {
        "started": last.group("started").strip(),
        "version": last.group("version"),
        "game": last.group("game").strip(),
        "pid": last.group("pid"),
        "line": last.group(0),
    }


_GAME_PROCESS_NAMES = {
    "client-win64-shipping.exe",
    "wuthering waves.exe",
}
_GAME_WATCH_LOCK = threading.Lock()
_GAME_WATCH_STARTED = False


def _process_row(process: psutil.Process) -> dict[str, object]:
    try:
        info = process.as_dict(
            attrs=["pid", "ppid", "name", "exe", "cmdline", "create_time"]
        )
        created = info.get("create_time")
        return {
            "pid": int(info.get("pid") or 0),
            "ppid": info.get("ppid"),
            "name": info.get("name") or "",
            "exe": info.get("exe") or "",
            "cmdline": " ".join(
                str(item) for item in (info.get("cmdline") or [])
            )[:500],
            "created": (
                time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(created))
                if created
                else ""
            ),
        }
    except (psutil.Error, OSError, ValueError, TypeError):
        return {}


def _parent_info(pid: object) -> dict[str, object]:
    try:
        parent = psutil.Process(int(pid or 0))
        return {
            "pid": parent.pid,
            "name": parent.name(),
            "exe": parent.exe(),
            "cmdline": " ".join(parent.cmdline())[:300],
        }
    except Exception as exc:  # noqa: BLE001
        return {"pid": pid, "error": f"{type(exc).__name__}: {exc}"}


def _game_process_rows() -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    try:
        # process_iter populates attrs lazily. Under commit pressure even
        # advancing it can raise WinError 1455. Query details only for the game.
        for process in psutil.process_iter(["name"]):
            if (process.info.get("name") or "").lower() not in _GAME_PROCESS_NAMES:
                continue
            row = _process_row(process)
            if row:
                rows.append(row)
    except (psutil.Error, OSError, MemoryError):
        # Keep partial results and retry on the next sample.
        pass
    rows.sort(key=lambda item: int(item.get("pid") or 0))
    return rows


def _visible_windows_for(pids: set[int]) -> list[dict[str, object]]:
    """Visible top-level windows of *pids*, including child control texts."""
    if os.name != "nt" or not pids:
        return []
    try:
        from . import window_probe

        return window_probe.enumerate_windows(
            pids=set(pids), visible_only=True, max_windows=80
        )
    except Exception:  # noqa: BLE001
        return []


def _is_dialog_like_window(window: dict[str, object]) -> bool:
    cls = str(window.get("class") or "")
    title = str(window.get("title") or "").strip()
    if cls in {"#32770", "#32768"}:
        return True
    if cls and cls != "UnrealWindow" and not title:
        return True
    return bool(cls and cls != "UnrealWindow" and window.get("texts"))


def _save_dialog_screenshot(window: dict[str, object]) -> str:
    """Save a PNG of a dialog window under the launcher log directory."""
    try:
        raw_hwnd = str(window.get("hwnd") or "").strip()
        if not raw_hwnd:
            return ""
        hwnd = (
            int(raw_hwnd, 16)
            if raw_hwnd.lower().startswith("0x")
            else int(raw_hwnd)
        )
        box = None
        rect = window.get("rect")
        if isinstance(rect, (list, tuple)) and len(rect) == 4:
            box = tuple(int(value) for value in rect)
        directory = startup_log.log_dir()
        if directory is None:
            return ""
        target_dir = Path(directory)
        target_dir.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        target = (
            target_dir
            / f"dialog-{window.get('pid')}-{hwnd:x}-{stamp}.png"
        )
        from . import window_probe

        if window_probe.capture_window_png(hwnd, target, rect=box):
            return str(target)
    except Exception as exc:  # noqa: BLE001
        startup_log.log(
            f"overtone-native: 捕获对话框截图失败: {exc}", "WARNING"
        )
    return ""


def _log_game_process_snapshot(tag: str) -> None:
    try:
        rows = _game_process_rows()
        for row in rows:
            pid = int(row.get("pid") or 0)
            if pid:
                row["token"] = _process_token_summary(pid)
        windows = _visible_windows_for(
            {int(item["pid"]) for item in rows if item.get("pid")}
        )
        startup_log.log(
            f"overtone-native: 进程快照[{tag}] count={len(rows)} "
            f"windows={json.dumps(windows, ensure_ascii=False)} "
            f"rows={json.dumps(rows, ensure_ascii=False)[:4000]}"
        )
    except Exception as exc:  # noqa: BLE001
        startup_log.log(
            f"overtone-native: 进程快照失败 {type(exc).__name__}: {exc}",
            "WARNING",
        )


def _process_token_summary(pid: int) -> str:
    """Return elevation and integrity level of *pid* (diagnostic only)."""
    if os.name != "nt":
        return ""
    try:
        import ctypes
        from ctypes import wintypes

        from . import medium_process

        medium_process._configure()
        handle = medium_process._kernel32.OpenProcess(0x1000, False, int(pid))
        if not handle:
            return f"open_error={ctypes.get_last_error()}"
        token = wintypes.HANDLE()
        try:
            if not medium_process._advapi32.OpenProcessToken(
                handle, 0x0008, ctypes.byref(token)
            ):
                return f"token_error={ctypes.get_last_error()}"
            elevated = medium_process._token_elevated(token)
            rid = medium_process._token_integrity_rid(token)
            integrity = f"0x{rid:x}" if rid is not None else "unknown"
            return f"elevated={elevated} integrity={integrity}"
        finally:
            if token:
                medium_process._kernel32.CloseHandle(token)
    except Exception as exc:  # noqa: BLE001
        return f"unknown({type(exc).__name__}: {exc})"


def _wait_pid_gone(pid: int | None, timeout: float = 3.5) -> None:
    """Let the looping client exit naturally so its real exit code is logged."""
    target = int(pid or 0)
    if target <= 0:
        return
    deadline = time.monotonic() + max(0.0, float(timeout))
    while time.monotonic() < deadline:
        if target not in _client_pids():
            return
        time.sleep(0.2)


def _watch_pid_exit(pid: int, name: str, started: float) -> None:
    try:
        process = psutil.Process(pid)
        code = process.wait(timeout=300)
        startup_log.log(
            f"overtone-native: 进程退出 pid={pid} name={name} "
            f"exit_code={code} lived={time.monotonic() - started:.2f}s"
        )
    except psutil.TimeoutExpired:
        pass
    except psutil.NoSuchProcess:
        startup_log.log(
            f"overtone-native: 进程已消失 pid={pid} name={name} "
            f"lived={time.monotonic() - started:.2f}s"
        )
    except Exception as exc:  # noqa: BLE001
        startup_log.log(
            f"overtone-native: 等待进程退出失败 pid={pid}: "
            f"{type(exc).__name__}: {exc}",
            "WARNING",
        )


def _game_process_watch_loop(duration: float = 300.0) -> None:
    started = time.monotonic()
    startup_log.log(
        f"overtone-native: 游戏进程监视启动 duration={duration:.0f}s"
    )
    seen: dict[int, dict[str, object]] = {}
    spawn_count = 0
    window_keys: set[tuple[int, str]] = set()
    for row in _game_process_rows():
        pid = int(row.get("pid") or 0)
        if pid:
            seen[pid] = row
    _log_game_process_snapshot("watch-start")
    while time.monotonic() - started < duration:
        current_rows = _game_process_rows()
        current = {int(row.get("pid") or 0): row for row in current_rows}
        for pid, row in current.items():
            if pid in seen:
                continue
            seen[pid] = row
            spawn_count += 1
            if spawn_count <= 80:
                enriched = dict(row)
                enriched["parent"] = _parent_info(row.get("ppid"))
                enriched["token"] = _process_token_summary(pid)
                startup_log.log(
                    "overtone-native: 进程出现 "
                    + json.dumps(enriched, ensure_ascii=False)
                )
            threading.Thread(
                target=_watch_pid_exit,
                args=(pid, str(row.get("name") or ""), time.monotonic()),
                name=f"overtone-wait-{pid}",
                daemon=True,
            ).start()
        for pid in list(seen):
            if pid not in current:
                seen.pop(pid, None)
        if current:
            for window in _visible_windows_for(set(current)):
                key = (
                    int(window["pid"]),
                    str(window.get("hwnd") or window.get("title") or ""),
                )
                if key in window_keys:
                    continue
                window_keys.add(key)
                if _is_dialog_like_window(window):
                    shot = _save_dialog_screenshot(window)
                    if shot:
                        window["screenshot"] = shot
                startup_log.log(
                    "overtone-native: 游戏窗口出现 "
                    + json.dumps(window, ensure_ascii=False)
                )
        time.sleep(0.25)
    startup_log.log(
        "overtone-native: 游戏进程监视结束 "
        f"共出现={spawn_count} 仍在={len(_game_process_rows())}"
    )


def _ensure_game_process_watch() -> None:
    global _GAME_WATCH_STARTED
    with _GAME_WATCH_LOCK:
        if _GAME_WATCH_STARTED:
            return
        _GAME_WATCH_STARTED = True
    threading.Thread(
        target=_game_process_watch_loop,
        name="overtone-game-watch",
        daemon=True,
    ).start()


def _client_pids() -> list[int]:
    pids: list[int] = []
    for row in _game_process_rows():
        if (str(row.get("name") or "").lower()) == "client-win64-shipping.exe":
            try:
                pids.append(int(row.get("pid") or 0))
            except (TypeError, ValueError):
                continue
    return sorted(pid for pid in pids if pid)


def _wait_native_game_process(timeout: float) -> tuple[bool, int | None]:
    """Wait until Client-Win64-Shipping.exe exists (same rules as before)."""
    from .launcher import GAME_PROCESS, WRAPPER_PROCESS, LaunchService

    started_at = time.monotonic()
    deadline = started_at + float(timeout)
    wrapper_seen = False
    wrapper_gone_at: float | None = None
    started = False
    while time.monotonic() < deadline:
        names = LaunchService._process_names()
        if GAME_PROCESS in names:
            started = True
            break
        if WRAPPER_PROCESS in names:
            wrapper_seen = True
            wrapper_gone_at = None
        elif wrapper_seen:
            if wrapper_gone_at is None:
                wrapper_gone_at = time.monotonic()
            elif time.monotonic() - wrapper_gone_at > 20.0:
                break
        elif time.monotonic() - started_at > 90.0:
            break
        time.sleep(1.0)
    if not started:
        return False, None
    pids = _client_pids()
    if pids:
        return True, pids[0]
    for process in psutil.process_iter(["name", "pid"]):
        try:
            if (process.info.get("name") or "").lower() == GAME_PROCESS:
                return True, int(process.info.get("pid") or 0) or None
        except Exception:
            continue
    return True, None


def _detect_client_restart_loop(
    first_pid: int | None, window: float = 2.5
) -> tuple[bool, list[int]]:
    """Detect the wrapper's rapid Client self-restart chain.

    On PC1-20-213 the UE bootstrap ``Wuthering Waves.exe`` strips
    ``-dx12``/``-d3d12`` from the Client command line; the Client then spawns
    a new copy of itself every ~0.5 s and exits with code 0 after ~2.4 s
    without ever creating a window.  Three distinct PIDs inside *window*
    seconds is enough to recognise it; a normal launch has one stable PID.
    """
    seen: set[int] = set()
    if first_pid:
        seen.add(int(first_pid))
    first_gone = False
    deadline = time.monotonic() + max(0.1, float(window))
    while time.monotonic() < deadline:
        current = set(_client_pids())
        seen.update(current)
        if first_pid and int(first_pid) not in current:
            first_gone = True
        if len(seen) >= 3:
            return True, sorted(seen)
        time.sleep(0.25)
    return bool(first_gone and len(seen) >= 2), sorted(seen)


def _wait_launch_run(
    log_path: Path | None, offset: int, timeout: float = 45.0
) -> dict[str, str] | None:
    run: dict[str, str] | None = None
    deadline = time.monotonic() + float(timeout)
    while time.monotonic() < deadline:
        text, _ = read_new_log(log_path, offset)
        if text:
            run = parse_run_line(text)
            if run:
                break
        time.sleep(0.5)
    return run


@dataclass
class OvertoneStatus:
    deployed: bool
    payload: str = ""
    version: str = ""
    problems: list[str] | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "deployed": self.deployed,
            "payload": self.payload,
            "version": self.version,
            "problems": self.problems or [],
        }


_NATIVE_CLIENTS: dict[tuple[str, ...], TimbreClient] = {}
_NATIVE_CLIENTS_LOCK = threading.Lock()


def close_native_clients() -> None:
    """Stop every hidden Timbre backend started by this process."""
    with _NATIVE_CLIENTS_LOCK:
        clients = list(_NATIVE_CLIENTS.values())
        _NATIVE_CLIENTS.clear()
    for client in clients:
        try:
            client.close()
        except Exception:
            pass


atexit.register(close_native_clients)


class OvertoneLauncher:
    """Deploy check + start for the Overtone DX12 mode.

    With ``config.overtone_native_backend`` (default) the launch, deployment,
    tier choice, Mod intake and updates are delegated to Timbre's own native
    backend via :class:`TimbreClient`/:class:`TimbreService`; the legacy
    Python implementation below remains only as a rollback path.
    """

    def __init__(
        self,
        config,
        game,
        asset_dir: Path | None = None,
        managed_mods: list[Path | str] | None = None,
        timbre_dir: Path | str | None = None,
        intake_state: Path | str | None = None,
        cache_root: Path | str | None = None,
        payload_root: Path | str | None = None,
        config_path: Path | str | None = None,
        asset_store=None,
    ) -> None:
        self.config = config
        self.game = game
        self.asset_store = asset_store
        self.asset_dir = Path(asset_dir) if asset_dir else None
        self.managed_mods = [Path(item) for item in (managed_mods or [])]
        self.timbre_dir = Path(timbre_dir) if timbre_dir else None
        self.intake_state = Path(intake_state) if intake_state else None
        self.cache_root = Path(cache_root) if cache_root else None
        self.payload_root = Path(payload_root) if payload_root else None
        self.config_path = Path(config_path) if config_path else None
        self.log_path = overtone_log_path()
        self._native_service: TimbreService | None = None
        self._runtime_version_cache = ""

    def _config_file(self) -> Path | None:
        if self.config_path is not None:
            return self.config_path
        if self.intake_state is not None:
            return self.intake_state.parent / "config.json"
        return None

    def _remember_elevated_direct(self) -> None:
        if bool(getattr(self.config, "overtone_elevated_direct", False)):
            return
        try:
            self.config.overtone_elevated_direct = True
            target = self._config_file()
            if target is not None:
                self.config.save(target)
            startup_log.log(
                "overtone-native: 已保存提权直启模式 "
                f"overtone_elevated_direct=true config={target}"
            )
        except Exception as exc:  # noqa: BLE001
            startup_log.log(
                f"overtone-native: 保存提权直启模式失败: {exc}", "WARNING"
            )

    def _forget_elevated_direct(self) -> None:
        try:
            if not bool(getattr(self.config, "overtone_elevated_direct", False)):
                return
            self.config.overtone_elevated_direct = False
            target = self._config_file()
            if target is not None:
                self.config.save(target)
            startup_log.log(
                "overtone-native: 已清除提权直启模式 "
                f"overtone_elevated_direct=false config={target}"
            )
        except Exception as exc:  # noqa: BLE001
            startup_log.log(
                f"overtone-native: 清除提权直启模式失败: {exc}", "WARNING"
            )

    def _start_client_elevated(
        self, selected: str, follow_game: bool | None
    ) -> dict[str, object]:
        """Launch Client-Win64-Shipping.exe directly with the launcher token."""
        from .launcher import shell_execute_runas

        client_exe = Path(self.game.win64) / "Client-Win64-Shipping.exe"
        elevated_args = ["-dx12"]
        if not follow_game:
            elevated_args.append(f"-krqlv={selected}")
        if not client_exe.is_file():
            raise AppError(
                ErrorCode.GAME_NOT_FOUND,
                f"启动目标不存在：{client_exe}",
                hint="检查游戏目录是否完整",
            )
        try:
            result = shell_execute_runas(
                client_exe, elevated_args, self.game.win64
            )
        except Exception as exc:  # noqa: BLE001
            raise AppError(
                ErrorCode.GAME_START_TIMEOUT,
                "提权直启客户端失败",
                detail=f"{type(exc).__name__}: {exc}",
            ) from exc
        startup_log.log(
            f"overtone-native: 提权直启 ShellExecuteW={result} "
            f"exe={client_exe} args={elevated_args}"
        )
        if result <= 32:
            raise AppError(
                ErrorCode.GAME_START_TIMEOUT,
                "提权直启客户端失败",
                hint="确认 UAC 已允许；也可先打开一次官方启动器",
                detail=f"ShellExecuteW={result} args={elevated_args}",
            )
        return {
            "elevated_direct": True,
            "shell_execute": result,
            "exe": str(client_exe),
            "args": elevated_args,
        }

    # ------------------------------------------------------------------ native
    def native_enabled(self) -> bool:
        return bool(getattr(self.config, "overtone_native_backend", True))

    def _preferred_library(self) -> Path | None:
        """The Mods folder the launcher should point Overtone at."""
        explicit = str(
            getattr(self.config, "overtone_library", "") or ""
        ).strip()
        if explicit:
            candidate = Path(os.path.expandvars(explicit))
            if candidate.is_dir():
                return candidate
        wwmi_dir = getattr(self.config, "wwmi_dir", "") or ""
        wwmi_mods = Path(wwmi_dir) / "Mods" if wwmi_dir else None
        jasm_mods = None
        try:
            from .overtone_import import jasm_mods_dir
            from .overtone_mods import iter_mod_roots

            candidate = jasm_mods_dir()
            if candidate is not None and iter_mod_roots(candidate):
                jasm_mods = candidate
        except Exception:
            jasm_mods = None
        return jasm_mods or wwmi_mods

    def _resolve_timbre_dir(self) -> Path:
        # Explicit dependency injection is also used by isolated diagnostics.
        if self.timbre_dir and (self.timbre_dir / "timbre.exe").is_file():
            return self.timbre_dir
        if self.payload_root is not None:
            bundled = self.payload_root / "timbre"
            if (bundled / "timbre.exe").is_file():
                return bundled
            raise AppError(
                ErrorCode.OVERTONE_PAYLOAD_MISSING,
                "便携包缺少模组组件",
                hint="请重新解压完整包，保留原来的 data 目录。",
            )
        configured = getattr(self.config, "timbre_exe", "") or ""
        try:
            from .overtone_import import find_timbre

            found = find_timbre(configured or None, self.timbre_dir)
            if found is not None and found.is_file():
                return found.parent
        except Exception:
            pass
        raise AppError(
            ErrorCode.OVERTONE_PAYLOAD_MISSING,
            "找不到模组组件",
            hint="请重新解压完整便携包。",
        )

    def native_service(self) -> TimbreService:
        if self._native_service is not None:
            return self._native_service
        timbre_dir = self._resolve_timbre_dir()
        baseline = None
        if self.payload_root is not None:
            candidate = self.payload_root / "overtone"
            if candidate.is_dir():
                baseline = candidate
        payload_dir = baseline if baseline is not None else None
        payload_ini = (
            baseline / "payload.ini"
            if baseline is not None and (baseline / "payload.ini").is_file()
            else None
        )
        kept_toml = (
            baseline / "kept.toml"
            if baseline is not None and (baseline / "kept.toml").is_file()
            else None
        )
        appdata = os.environ.get("APPDATA", "")
        localappdata = os.environ.get("LOCALAPPDATA", "")
        key = (
            str(timbre_dir.resolve()).lower(),
            str(payload_dir.resolve()).lower() if payload_dir else "",
            str(payload_ini.resolve()).lower() if payload_ini else "",
            str(kept_toml.resolve()).lower() if kept_toml else "",
            appdata.lower(),
            localappdata.lower(),
        )
        env_extra: dict[str, str] = {}
        if bool(getattr(self.config, "overtone_update_check", True)):
            try:
                route = update_network.choose_network_route()
                startup_log.log(f"update-net: 启动前网络预检 {route.describe()}")
                env_extra = update_network.timbre_network_env(route)
            except Exception as exc:  # noqa: BLE001
                startup_log.log(
                    f"update-net: 网络预检异常: {exc}", "WARNING"
                )
        with _NATIVE_CLIENTS_LOCK:
            client = _NATIVE_CLIENTS.get(key)
            if client is None or client._closed:
                client = TimbreClient(
                    timbre_dir,
                    payload_dir=payload_dir,
                    payload_ini=payload_ini,
                    kept_toml=kept_toml,
                    env_extra=env_extra,
                )
                _NATIVE_CLIENTS[key] = client
        self._native_service = TimbreService(client)
        return self._native_service

    def native_provision(self, on_status: Callable[[str], None] | None = None) -> None:
        try:
            settings_changed = False
            try:
                settings_changed = ensure_overtone_install(
                    Path(self.game.root)
                )
                if settings_changed:
                    startup_log.log(
                        "overtone-native: 已同步 Overtone 游戏目录 "
                        f"{self.game.root}"
                    )
            except Exception as exc:  # noqa: BLE001
                startup_log.log(
                    f"overtone-native: 同步 Overtone 游戏目录失败: {exc}",
                    "WARNING",
                )
            service = self.native_service()
            library = self._preferred_library()
            self._check_native_build()
            if isinstance(service, TimbreService):
                current = service.game_config().get("mods_root")
                if current and Path(current).is_dir():
                    library = Path(current)
                if library:
                    _validate_library_location(library, self.game.root)
                    if not library.is_dir() and library.parent.is_dir() and library.name == "Mods":
                        try:
                            library.mkdir(exist_ok=True)
                        except OSError as exc:
                            raise AppError(
                                ErrorCode.OVERTONE_MOD_PROFILE, f"无法创建 Mod 库：{library}",
                                context={"choose_library": True}, detail=str(exc),
                            ) from exc
                if not library or not library.is_dir():
                    raise AppError(
                        ErrorCode.OVERTONE_MOD_PROFILE, "原 Mod 库目录已失效，请重新选择。",
                        context={"choose_library": True},
                    )
            report = service.provision(
                library=library, install=Path(self.game.root)
            )
            if isinstance(report, dict):
                if report.get("kept") == "copied":
                    startup_log.log(
                        "overtone: 已写入随包 baseline payload 与 kept.toml"
                    )
                if report.get("game_config_changed"):
                    startup_log.log(
                        "overtone-native: 已同步 Timbre 游戏目录 "
                        f"{self.game.root}（已重启隐藏后端以加载新配置）"
                    )
            if settings_changed:
                client = getattr(service, "client", None)
                if client is not None:
                    try:
                        client.stand_down()
                    except Exception:  # noqa: BLE001
                        pass
        except AppError:
            raise
        except TimbreError as exc:
            raise AppError(
                ErrorCode.OVERTONE_PAYLOAD_MISSING,
                "模组组件初始化失败",
                detail=str(exc),
            ) from exc

    def _overtone_payload_dir(self) -> Path | None:
        """The Overtone payload directory Timbre actually deploys from."""
        appdata = os.environ.get("APPDATA", "")
        if appdata:
            candidate = Path(appdata) / "Overtone" / "payload"
            if candidate.is_dir():
                return candidate
        if self.payload_root is not None:
            candidate = self.payload_root / "overtone"
            if candidate.is_dir():
                return candidate
        configured = str(getattr(self.config, "overtone_payload", "") or "").strip()
        if configured:
            candidate = Path(configured)
            if candidate.is_dir():
                return candidate
        return None

    def _local_runtime_fingerprints(self) -> dict[str, str]:
        """Local runtime file hashes keyed by their official release names.

        Checks both Overtone generations:
        * old payload/game host: ``overtone-dxgi.dll`` -> ``dxgi.dll``;
        * 26.1231+: ``overtone-d3d12-runtime.dll`` -> deployed ``d3d12.dll``.
        The old 40 KiB ``overtone-d3d12.dll`` stub is intentionally ignored
        because its hash is identical across releases.
        """
        fingerprints: dict[str, str] = {}
        payload_dir = self._overtone_payload_dir()
        if payload_dir is not None:
            for name in ("overtone-dxgi.dll", "overtone-d3d12-runtime.dll"):
                candidate = payload_dir / name
                if candidate.is_file():
                    try:
                        fingerprints[name] = update_network.sha256_file(
                            candidate
                        )
                    except OSError:
                        pass
        win64 = Path(self.game.win64)
        for deployed, source_name in (
            ("dxgi.dll", "overtone-dxgi.dll"),
            ("d3d12.dll", "overtone-d3d12-runtime.dll"),
        ):
            candidate = win64 / deployed
            if not candidate.is_file():
                continue
            if deployed == "d3d12.dll" and not is_overtone_d3d12_runtime(
                candidate
            ):
                continue
            if source_name in fingerprints:
                # The payload is what Timbre deploys from; an old game-folder
                # copy must not mask a freshly updated payload runtime.
                continue
            try:
                fingerprints[source_name] = update_network.sha256_file(
                    candidate
                )
            except OSError:
                pass
        return fingerprints

    def _local_runtime_changes_version(self) -> str:
        payload_dir = self._overtone_payload_dir()
        if payload_dir is None:
            return ""
        return update_network.read_runtime_changes_version(
            payload_dir / "changes.toml"
        )

    def _detect_overtone_runtime_version(self, index_text: str) -> str:
        """Detect the installed Overtone runtime version from local state."""
        if index_text:
            detected = update_network.identify_runtime_version_from_files(
                index_text, self._local_runtime_fingerprints()
            )
            # 26.1231 moves the runtime DLLs out of the payload after deploy;
            # changes.toml stays and names the installed payload version.  An
            # old game-folder copy can still match an older release, so trust
            # the newer of the two.
            change_version = self._local_runtime_changes_version()
            if change_version and (
                not detected
                or update_network.is_newer_version(change_version, detected)
            ):
                detected = change_version
            if detected:
                return detected
        localappdata = os.environ.get("LOCALAPPDATA", "")
        if localappdata:
            log_path = Path(localappdata) / "Overtone" / "wuwa" / "overtone.log"
            try:
                if log_path.is_file():
                    text = log_path.read_text(
                        encoding="utf-8", errors="replace"
                    )
                    versions = re.findall(
                        r"by overtone\s+([0-9]+(?:\.[0-9]+)+)", text
                    )
                    if versions:
                        return versions[-1]
            except OSError:
                pass
        return ""

    def overtone_runtime_version(self, index_text: str = "") -> str:
        """Detect the local Overtone runtime version against the index."""
        detected = self._detect_overtone_runtime_version(index_text)
        if detected:
            self._runtime_version_cache = detected
            return detected
        return OVERTONE_VERSION

    def current_overtone_version(self) -> str:
        """Local Overtone runtime version for the UI (no network needed)."""
        cached = str(getattr(self, "_runtime_version_cache", "") or "")
        if cached:
            return cached
        payload_dir = self._overtone_payload_dir()
        index_text = ""
        appdata = os.environ.get("APPDATA", "")
        candidates: list[Path] = []
        if appdata:
            candidates.append(
                Path(appdata) / "com.timbre.app" / "releases" / "kept.toml"
            )
        if payload_dir is not None:
            candidates.append(payload_dir / "kept.toml")
        for candidate in candidates:
            try:
                if candidate.is_file():
                    index_text = candidate.read_text(
                        encoding="utf-8", errors="replace"
                    )
                    if index_text:
                        break
            except OSError:
                continue
        detected = self._detect_overtone_runtime_version(index_text)
        if detected:
            self._runtime_version_cache = detected
            return detected
        return OVERTONE_VERSION

    def timbre_version(self) -> str:
        """Display version of the Timbre executable this launcher uses."""
        try:
            from .timbre_update import display_version

            exe = self._resolve_timbre_dir() / "timbre.exe"
            return display_version(exe)
        except Exception:
            return ""

    def _check_native_build(self) -> None:
        """An older reader can silently leave a newer library untouched."""
        current = self.timbre_version()
        if not current:
            return
        index = self._local_release_index_text()
        latest = update_network.parse_latest_products(index).get("timbre") if index else ""
        if latest and update_network.is_newer_version(latest, current):
            raise AppError(
                ErrorCode.MODE_ASSET_MISSING,
                f"模组组件需要更新（{current} → {latest}）",
                context={"runtime_update_required": True},
                hint="请先更新 Overtone 组件，再导入或启动，以免旧版本跳过模组库。",
            )

    def _prepare_native_library(self, service: TimbreService) -> None:
        try:
            _, _, migrated = service.prepare_library(
                describe=bool(getattr(self.config, "overtone_auto_intake", True))
            )
        except TimbreError as exc:
            raise AppError(
                ErrorCode.SWITCH_FAILED, "原生模组库同步失败", detail=str(exc)
            ) from exc
        if migrated:
            startup_log.log(f"overtone-native: 原生迁移 {len(migrated)} 个 Mod")

    _RUNTIME_RUNTIME_TARGETS = frozenset(
        {
            "d3d12.dll",
            "dxgi.dll",
            "version.dll",
            "dxcompiler.dll",
            "overtone.settings.json",
        }
    )

    def _runtime_files_missing(self) -> list[str]:
        win64 = Path(self.game.win64)
        old_missing = [
            name for name in OVERTONE_WIN64_FILES if not (win64 / name).is_file()
        ]
        if not old_missing:
            return []
        # Overtone 26.1231+ deploys a single full runtime as d3d12.dll (no
        # dxgi.dll/version.dll).  Treat that layout as complete too.
        if is_overtone_d3d12_runtime(win64 / "d3d12.dll") and (
            win64 / "overtone.settings.json"
        ).is_file():
            return []
        return old_missing

    @staticmethod
    def _step_refused(step: object) -> bool:
        if not isinstance(step, dict):
            return False
        did = str(step.get("did") or "").lower()
        if did in {"refused", "blocked"}:
            return True
        label = str(step.get("label") or "").lower()
        return any(
            marker in label
            for marker in (
                "拒绝访问",
                "os error 5",
                "another tool's",
                "occupant_changed",
                "foreign_occupant",
                "changed occupant",
                "deployment conflict",
                "resolve deployment",
                "rename or remove",
                "target is held",
                "is held until",
            )
        )

    @staticmethod
    def _is_held_text(text: object) -> bool:
        value = str(text or "").lower()
        return (
            "target is held" in value
            or "is held until" in value
            or "held (unknown)" in value
        )

    @staticmethod
    def _is_occupant_text(text: object) -> bool:
        value = str(text or "").lower()
        return (
            "occupant_changed" in value
            or "foreign_occupant" in value
            or "changed occupant" in value
            or "another tool's" in value
            or "deployment conflict" in value
            or "resolve deployment conflicts" in value
            or "rename or remove it" in value
        )

    def _runtime_path_from_text(self, text: object) -> Path | None:
        raw = str(text or "")
        if not raw:
            return None
        win64 = Path(self.game.win64)
        pattern = re.compile(
            re.escape(str(win64)) + r"[\/]([^\/\s]+)", re.I
        )
        for match in pattern.finditer(raw):
            name = match.group(1).strip().rstrip(".,;:")
            if name.lower() not in self._RUNTIME_RUNTIME_TARGETS:
                continue
            candidate = win64 / name
            try:
                if candidate.resolve().parent != win64.resolve():
                    continue
            except OSError:
                pass
            return candidate
        lowered = raw.lower()
        for name in self._RUNTIME_RUNTIME_TARGETS:
            if name.lower() in lowered:
                candidate = win64 / name
                if candidate.exists():
                    return candidate
        return None

    def _blocking_runtime_paths(
        self, steps: object = None, error_text: str = ""
    ) -> list[Path]:
        texts: list[str] = []
        if error_text:
            texts.append(str(error_text))
        if isinstance(steps, list):
            for step in steps:
                if not isinstance(step, dict):
                    continue
                label = str(step.get("label") or "")
                did = str(step.get("did") or "").lower()
                if did in {"blocked", "refused"} or self._is_occupant_text(
                    label
                ):
                    texts.append(label)
        found: list[Path] = []
        seen: set[str] = set()
        for text in texts:
            if not (
                self._is_occupant_text(text)
                or "another tool's" in text.lower()
                or "rename or remove" in text.lower()
            ):
                continue
            path = self._runtime_path_from_text(text)
            if path is None:
                continue
            key = str(path).lower()
            if key in seen:
                continue
            seen.add(key)
            found.append(path)
        return found

    def _backup_runtime_file(self, path: Path) -> Path | None:
        cache_root = getattr(self, "cache_root", None)
        if cache_root is None:
            return None
        stamp = time.strftime("%Y%m%d-%H%M%S")
        backup_root = (
            Path(cache_root) / "overtone-deploy-backup" / stamp
        )
        try:
            backup_root.mkdir(parents=True, exist_ok=True)
            target = backup_root / path.name
            if not target.exists():
                shutil.copy2(path, target)
            return target
        except OSError as exc:
            startup_log.log(
                f"overtone-native: 备份阻挡部署的旧文件失败 {path}: {exc}",
                "WARNING",
            )
            return None

    def _clear_blocking_runtime_file(
        self, path: Path | None, reason: str = ""
    ) -> bool:
        if path is None:
            return False
        win64 = Path(self.game.win64)
        try:
            if path.resolve().parent != win64.resolve():
                return False
        except OSError:
            return False
        if path.name.lower() not in self._RUNTIME_RUNTIME_TARGETS:
            return False
        if not path.is_file():
            return False
        backup = self._backup_runtime_file(path)
        try:
            from .mode_assets import remove_path

            remove_path(path)
        except Exception as exc:  # noqa: BLE001
            startup_log.log(
                f"overtone-native: 移除阻挡部署的旧文件失败 {path}: {exc}",
                "WARNING",
            )
            return False
        startup_log.log(
            "overtone-native: 已清理阻挡 Timbre 部署的旧运行时文件 "
            f"{path.name} ({reason or 'blocked'})"
            + (f" backup={backup}" if backup else "")
        )
        return True

    def _local_release_index_text(self) -> str:
        appdata = os.environ.get("APPDATA", "")
        candidates: list[Path] = []
        if appdata:
            candidates.append(
                Path(appdata) / "com.timbre.app" / "releases" / "kept.toml"
            )
        payload_dir = self._overtone_payload_dir()
        if payload_dir is not None:
            candidates.append(payload_dir / "kept.toml")
        for candidate in candidates:
            try:
                if candidate.is_file():
                    text = candidate.read_text(
                        encoding="utf-8", errors="replace"
                    )
                    if text:
                        return text
            except OSError:
                continue
        return ""

    def _clear_legacy_overtone_layout(self) -> bool:
        """Back up and remove Overtone-named Win64 files after a deploy conflict.

        Timbre 26.1231 reports pathless deployment conflicts when Win64 holds
        an old/damaged Overtone deployment record (e.g. an old dxgi/version
        layout plus launcher baseline leftovers).  Removing the five managed
        names lets Timbre rewrite its own current layout; every removed file
        is first copied to ``cache/overtone-deploy-backup-*``.
        """
        win64 = Path(self.game.win64)
        changed = False
        for name in sorted(self._RUNTIME_RUNTIME_TARGETS):
            target = win64 / name
            try:
                if not target.is_file():
                    continue
                if self._clear_blocking_runtime_file(
                    target, "deployment conflict"
                ):
                    changed = True
            except OSError:
                continue
        return changed

    def _runtime_local_candidate(
        self, name: str, expected: str
    ) -> Path | None:
        """Find an existing copy of a runtime file with the expected SHA-256."""
        from . import update_network

        digest = str(expected or "").lower()
        if len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
            return None
        return update_network.runtime_candidate(
            name, digest, Path(self.game.win64),
            self.payload_root / "overtone" if self.payload_root else None,
        )

    def _copy_runtime_file_atomic(self, source: Path, dest: Path) -> None:
        dest.parent.mkdir(parents=True, exist_ok=True)
        temp = dest.with_name(f".{dest.name}.{os.getpid()}.repair")
        try:
            shutil.copy2(source, temp)
            os.replace(temp, dest)
        finally:
            try:
                if temp.exists():
                    temp.unlink()
            except OSError:
                pass

    def _cache_runtime_objects(self, payload: Path, pins: dict[str, str]) -> None:
        """Timbre can consume payload files and then request them by digest."""
        local = os.environ.get("LOCALAPPDATA")
        if not local:
            return
        objects = Path(local) / "backline" / "objects"
        for name, digest in pins.items():
            if len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
                continue
            dest = objects / digest
            source = payload / name
            try:
                if dest.is_file() and update_network.sha256_file(dest) == digest:
                    continue
                if source.is_file() and update_network.sha256_file(source) == digest:
                    self._copy_runtime_file_atomic(source, dest)
            except OSError as exc:
                startup_log.log(f"Overtone 缓存写入失败 {name}: {exc}", "WARNING")

    def _repair_runtime_payload_file(
        self,
        payload_dir: Path,
        entry: dict[str, object],
        *,
        route=None,
        on_status=None,
    ) -> None:
        from . import update_network

        name = str(entry.get("name") or "")
        url = str(entry.get("url") or "")
        if not name:
            raise RuntimeError("运行时索引缺少文件名")
        dest = payload_dir / name
        size = int(entry.get("size") or 0)
        expected = str(entry.get("sha256") or "").lower()
        local = self._runtime_local_candidate(name, expected)
        if local is not None:
            if on_status:
                on_status(f"正在从本机恢复 Overtone 文件：{name}")
            self._copy_runtime_file_atomic(local, dest)
            startup_log.log(
                f"overtone-native: 已从本地副本补齐运行时文件 {name} <- {local}"
            )
            return
        if not url:
            raise RuntimeError(f"运行时索引缺少文件地址：{name}")
        startup_log.log(
            f"overtone-native: 本地缺少 {name}（{size} bytes），"
            "改由启动器镜像下载补齐"
        )
        last_bytes = -1

        def progress(done: int, total: int) -> None:
            nonlocal last_bytes
            if on_status:
                action = "正在重试" if done <= last_bytes and done < total else "正在下载"
                on_status(f"{action} {name}  {done / 1048576:.2f} / {total / 1048576:.2f} MB")
            last_bytes = done

        progress(0, size)
        update_network.download_file(
            url,
            dest,
            progress=progress,
            sha256=expected,
            size=size,
            route=route,
            timeout=900.0,
            chunk_size=4 * 1024 * 1024,
        )
        startup_log.log(f"overtone-native: 已补齐运行时文件 {name}")

    def ensure_native_runtime_ready(
        self, on_status: Callable[[str], None] | None = None
    ) -> None:
        """Check the local Overtone runtime before asking Timbre to deploy.

        Timbre 26.1231 no longer updates the Overtone runtime from the
        launcher's payload table in the same way: if the payload is from an
        older release it tries to download files from ``dl.overtone.tools``
        (404) and GitHub (often unreachable), hanging ``deploy_runtime`` until
        IPC timeout.  If the installed runtime is behind the synced release
        index, stop early and tell the user to click the update button.
        Also repair the payload files Timbre needs for deployment
        (``overtone.settings.json`` / ``dxcompiler.dll``) through the launcher's
        official mirror if a concurrent Timbre restart consumed them.
        """
        appdata = os.environ.get("APPDATA", "")
        if not appdata:
            return
        payload_dir = Path(appdata) / "Overtone" / "payload"
        if not payload_dir.is_dir():
            try:
                payload_dir.mkdir(parents=True, exist_ok=True)
            except OSError:
                return
        index_text = self._local_release_index_text()
        if not index_text:
            return
        from . import update_network

        latest_map = update_network.parse_latest_products(index_text)
        latest_runtime = latest_map.get("runtime") or ""
        fingerprints: dict[str, str] = {}
        for name in update_network.RUNTIME_VERSION_FILES:
            candidate = payload_dir / name
            if candidate.is_file():
                try:
                    fingerprints[name] = update_network.sha256_file(
                        candidate
                    )
                except OSError:
                    pass
        win64 = Path(self.game.win64)
        for deployed, source_name in (
            ("dxgi.dll", "overtone-dxgi.dll"),
            ("d3d12.dll", "overtone-d3d12-runtime.dll"),
        ):
            candidate = win64 / deployed
            if not candidate.is_file():
                continue
            if deployed == "d3d12.dll" and not is_overtone_d3d12_runtime(
                candidate
            ):
                continue
            if source_name in fingerprints:
                continue
            try:
                fingerprints[source_name] = update_network.sha256_file(
                    candidate
                )
            except OSError:
                pass
        local_runtime = update_network.identify_runtime_version_from_files(
            index_text, fingerprints
        )
        change_version = update_network.read_runtime_changes_version(
            payload_dir / "changes.toml"
        )
        if change_version and (
            not local_runtime
            or update_network.is_newer_version(
                change_version, local_runtime
            )
        ):
            local_runtime = change_version
        if not local_runtime:
            local_runtime = OVERTONE_VERSION
        if (
            latest_runtime
            and local_runtime
            and update_network.is_newer_version(
                latest_runtime, local_runtime
            )
        ):
            raise AppError(
                ErrorCode.MODE_ASSET_MISSING,
                "Overtone 运行时尚未更新"
                f"（当前 {local_runtime} → 最新 {latest_runtime}）",
                context={"runtime_update_required": True},
                hint=(
                    "请先点击界面顶栏带红点的「更新」按钮完成 Overtone "
                    "运行时更新，再开始游戏；模组组件 已更新时旧运行时"
                    "会尝试联网补包并导致部署超时"
                ),
            )
        release = update_network.find_runtime_release(
            index_text, local_runtime
        ) or update_network.find_runtime_release(index_text)
        if not release:
            return
        needed: list[dict[str, object]] = []
        pins: dict[str, str] = {}
        repair_names = {
            "NOTICES.txt",
            "TERMS.txt",
            "overtone.settings.json",
            "overtone-d3d12-runtime.dll",
            "overtone-d3d12.dll",
            "overtone-start.dll",
            "changes.toml",
            "dxcompiler.dll",
        }
        # Legacy 26.1224 layout needed overtone-dxgi.dll; keep repairing it
        # only when that is the installed runtime generation.
        if not update_network.is_newer_version(local_runtime, "26.1224.0"):
            repair_names.add("overtone-dxgi.dll")
        for entry in release.get("files") or []:
            if not isinstance(entry, dict):
                continue
            name = str(entry.get("name") or "")
            if name not in repair_names:
                continue
            expected = str(entry.get("sha256") or "").lower()
            pins[name] = expected
            dest = payload_dir / name
            ok = False
            if dest.is_file() and expected:
                try:
                    ok = (
                        update_network.sha256_file(dest).lower()
                        == expected
                    )
                except OSError:
                    ok = False
            if not ok:
                needed.append(entry)
        # dxcompiler.dll is not listed in the runtime release index, but
        # Timbre needs it; repair from the local pin when a copy exists.
        dxc_pin = str(OVERTONE_PINS.get("dxcompiler.dll") or "").lower()
        dxc_dest = payload_dir / "dxcompiler.dll"
        if dxc_pin and "dxcompiler.dll" not in pins:
            pins["dxcompiler.dll"] = dxc_pin
            dxc_ok = False
            try:
                dxc_ok = (
                    dxc_dest.is_file()
                    and update_network.sha256_file(dxc_dest).lower()
                    == dxc_pin
                )
            except OSError:
                dxc_ok = False
            if not dxc_ok:
                local_dxc = self._runtime_local_candidate(
                    "dxcompiler.dll", dxc_pin
                )
                if local_dxc is not None:
                    self._copy_runtime_file_atomic(local_dxc, dxc_dest)
                    startup_log.log(
                        "overtone-native: 已从本地副本补齐运行时文件 "
                        f"dxcompiler.dll <- {local_dxc}"
                    )
        if not needed:
            self._cache_runtime_objects(payload_dir, pins)
            return
        if on_status:
            on_status(
                "正在补齐 Overtone 运行时文件："
                + ", ".join(str(e.get("name")) for e in needed)
            )
        for entry in needed:
            try:
                self._repair_runtime_payload_file(
                    payload_dir, entry, on_status=on_status
                )
            except Exception as exc:  # noqa: BLE001
                raise AppError(
                    ErrorCode.MODE_ASSET_MISSING,
                    f"Overtone 运行时文件缺失且无法补齐：{entry.get('name')}",
                    hint=(
                        "请点击顶栏「更新」重新下载 Overtone 运行时，"
                        "或检查网络后重试"
                    ),
                    detail=str(exc),
                ) from exc
        self._cache_runtime_objects(payload_dir, pins)

    def _retire_old_hosts(self) -> bool:
        """Keep old DXGI/start hooks out of the D3D12-only deployment."""
        win64 = Path(self.game.win64)
        targets = []
        for name, source in (
            ("dxgi.dll", "overtone-dxgi.dll"),
            ("version.dll", "overtone-start.dll"),
        ):
            path = win64 / name
            if path.is_file() and is_overtone_file(source, path):
                targets.append(path)
        if not targets:
            return False
        if _client_pids():
            raise AppError(ErrorCode.MODE_ASSET_MISSING, "请先退出游戏再清理旧版 Overtone")
        removed = []
        try:
            if self.cache_root is None:
                raise OSError("缺少运行时备份目录")
            root = Path(self.cache_root) / "overtone-deploy-backup"
            root.mkdir(parents=True, exist_ok=True)
            backup = Path(tempfile.mkdtemp(prefix="legacy-", dir=root))
            for path in targets:
                if path.is_symlink() or path.resolve().parent != win64.resolve():
                    raise OSError(f"非普通运行时文件: {path.name}")
                shutil.copy2(path, backup / path.name)
            for path in targets:
                if sha256_file(path) != sha256_file(backup / path.name):
                    raise OSError(f"备份校验失败: {path.name}")
                path.unlink()
                removed.append(path)
        except OSError as exc:
            for path in removed:
                if not path.exists():
                    shutil.copy2(backup / path.name, path)
            raise AppError(
                ErrorCode.ELEVATION_REQUIRED if isinstance(exc, PermissionError)
                else ErrorCode.MODE_ASSET_MISSING,
                "旧版 Overtone 文件清理失败，已暂停部署",
                hint="退出游戏后以管理员身份重试",
                detail=str(exc),
            ) from exc
        startup_log.log(f"overtone-native: 已备份并移除旧版入口 {targets} -> {backup}")
        return True

    def _call_native_deploy(
        self,
        service,
        on_status: Callable[[str], None] | None = None,
        *,
        attempts: int = 48,
        delay: float = 0.5,
    ):
        """Call Timbre ``deploy_runtime`` with held/occupant recovery.

        Timbre 26.1231 holds Win64 briefly after the game exits
        (``target is held``) and refuses to overwrite a foreign/old
        ``d3d12.dll`` left by an earlier baseline restore
        (``occupant_changed`` / "another tool's").  Retrying clears the hold;
        removing the blocked Overtone-named file (after backup) lets Timbre
        own it again and redeploy the current runtime.
        """
        last_error: Exception | None = None
        for attempt in range(max(1, int(attempts))):
            try:
                steps = service.deploy()
            except TimbreCommandError as exc:
                last_error = exc
                text = str(exc)
                if "is an older overtone's" in text.lower():
                    if attempt + 1 < attempts and self._retire_old_hosts():
                        continue
                    raise
                if self._is_held_text(text) or self._is_occupant_text(text):
                    if attempt + 1 < int(attempts):
                        cleared = False
                        for path in self._blocking_runtime_paths(
                            error_text=text
                        ):
                            cleared = (
                                self._clear_blocking_runtime_file(
                                    path, "occupant"
                                )
                                or cleared
                            )
                        if (
                            not cleared
                            and self._is_occupant_text(text)
                        ):
                            cleared = self._clear_legacy_overtone_layout()
                        if attempt == 0 or attempt % 4 == 0:
                            startup_log.log(
                                "overtone-native: Timbre deploy_runtime 暂不可用"
                                f"（{'held' if self._is_held_text(text) else 'occupant_changed'}），"
                                f"等待后重试 ({attempt + 1}/{attempts})",
                                "WARNING",
                            )
                        time.sleep(0.2 if cleared else delay)
                        continue
                raise
            if isinstance(steps, list) and any(
                isinstance(step, dict)
                and "is an older overtone's" in str(step.get("label")).lower()
                for step in steps
            ):
                if attempt + 1 < attempts and self._retire_old_hosts():
                    continue
                return steps
            blocked = self._blocking_runtime_paths(steps=steps)
            if blocked and attempt + 1 < int(attempts):
                cleared = False
                for path in blocked:
                    cleared = (
                        self._clear_blocking_runtime_file(
                            path, "blocked by Timbre"
                        )
                        or cleared
                    )
                if cleared:
                    time.sleep(0.2)
                    continue
            if (
                isinstance(steps, list)
                and any(
                    isinstance(step, dict)
                    and self._is_occupant_text(step.get("label"))
                    for step in steps
                )
                and not blocked
                and attempt + 1 < int(attempts)
            ):
                if self._clear_legacy_overtone_layout():
                    time.sleep(0.2)
                    continue
            return steps
        if last_error is not None:
            raise last_error
        return []

    def _deploy_runtime_with_launcher(
        self, on_status: Callable[[str], None] | None = None
    ) -> list[str]:
        """Copy Overtone's runtime files with the already-elevated launcher.

        Timbre runs at medium integrity for WebView2, so its ``deploy_runtime``
        returns ``Refused`` on a game under ``Program Files`` (os error 5) and
        stops before placing d3d12/dxgi/version.dll; the game then starts
        without Overtone at all (no overlay, no mods).  The launcher itself is
        elevated for Overtone mode, so mirror the five pinned files here and
        keep backups of any file replaced.
        """
        payload_dir = self._overtone_payload_dir()
        candidates = [payload_dir] if payload_dir is not None else []
        if self.payload_root is not None:
            bundled = Path(self.payload_root) / "overtone"
            if bundled not in candidates:
                candidates.append(bundled)
        files = {name: dst for name, (dst, _) in OVERTONE_FILES.items()}
        modern = "overtone-d3d12-runtime.dll"
        if payload_dir:
            version = update_network.read_runtime_changes_version(
                payload_dir / "changes.toml"
            )
            if version and update_network.is_newer_version(version, "26.1224.0"):
                if not is_overtone_d3d12_runtime(payload_dir / modern):
                    self.ensure_native_runtime_ready(on_status)
                if not is_overtone_d3d12_runtime(payload_dir / modern):
                    raise AppError(
                        ErrorCode.OVERTONE_PAYLOAD_MISSING,
                        "缺少当前版本的 Overtone D3D12 运行时",
                        hint="请在顶栏更新 Overtone 后重试",
                    )
                files = {
                    modern: "d3d12.dll",
                    "dxcompiler.dll": "dxcompiler.dll",
                    "overtone.settings.json": "overtone.settings.json",
                }
                candidates = [payload_dir]
        complete = [
            candidate
            for candidate in candidates
            if candidate is not None
            and all(
                (candidate / source_name).is_file()
                for source_name in files
            )
        ]
        if complete:
            payload_dir = complete[0]
        elif payload_dir is None and candidates:
            payload_dir = candidates[0]
        if payload_dir is None:
            raise AppError(
                ErrorCode.OVERTONE_PAYLOAD_MISSING,
                "Overtone 运行时 payload 缺失",
                hint="确认便携包包含 payload\\overtone 或 %APPDATA%\\Overtone\\payload",
            )
        win64 = Path(self.game.win64)
        if not win64.is_dir():
            raise AppError(
                ErrorCode.GAME_NOT_FOUND,
                f"游戏 Win64 目录不存在：{win64}",
                hint="检查游戏目录是否完整",
            )
        from .win32 import is_admin

        if not is_admin():
            raise AppError(
                ErrorCode.ELEVATION_REQUIRED,
                "Overtone 运行时部署需要管理员权限",
                hint="在启动器里选择「以管理员重启」后再启动 Overtone",
                detail=(
                    "模组组件 中权限无法写入游戏目录（拒绝访问），"
                    "当前启动器也不是管理员"
                ),
            )
        if modern in files:
            self._retire_old_hosts()
        stamp = time.strftime("%Y%m%d-%H%M%S")
        backup_root = (
            Path(self.cache_root) / "overtone-deploy-backup" / stamp
            if self.cache_root is not None
            else None
        )
        copied: list[str] = []
        for source_name, target_name in files.items():
            source = payload_dir / source_name
            if not source.is_file():
                raise AppError(
                    ErrorCode.OVERTONE_PAYLOAD_MISSING,
                    f"Overtone 运行时文件缺失：{source_name}",
                    hint="重新解压便携包或让启动器重新 seed payload",
                    detail=str(source),
                )
            target = win64 / target_name
            try:
                if target.is_file():
                    try:
                        if sha256_file(target).lower() == sha256_file(source).lower():
                            continue
                    except OSError:
                        pass
                    if backup_root is not None:
                        backup_root.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(target, backup_root / target_name)
                temp = target.with_name(
                    f".{target_name}.overtone-{os.getpid()}.tmp"
                )
                shutil.copy2(source, temp)
                os.replace(temp, target)
            except PermissionError as exc:
                raise AppError(
                    ErrorCode.ELEVATION_REQUIRED,
                    f"写入游戏目录被拒绝：{target_name}",
                    hint="在启动器里选择「以管理员重启」后再启动 Overtone",
                    detail=f"{target}: {exc}",
                ) from exc
            except OSError as exc:
                raise AppError(
                    ErrorCode.MODE_ASSET_MISSING,
                    f"部署 Overtone 运行时失败：{target_name}",
                    hint="检查游戏是否正在运行、磁盘空间和目录权限",
                    detail=f"{target}: {exc}",
                ) from exc
            copied.append(target_name)
        if copied:
            startup_log.log(
                "overtone-native: 启动器管理员兜底部署完成 "
                f"payload={payload_dir} win64={win64} files={copied}"
                + (f" backup={backup_root}" if backup_root else "")
            )
            if on_status:
                on_status(
                    "已以管理员权限部署 Overtone 运行时：" + ", ".join(copied)
                )
        return copied

    def _ensure_runtime_deployed(
        self,
        steps: object,
        on_status: Callable[[str], None] | None = None,
    ) -> object:
        """Fall back to launcher-side deployment when Timbre was refused."""
        step_list = steps if isinstance(steps, list) else []
        refused = [step for step in step_list if self._step_refused(step)]
        missing = self._runtime_files_missing()
        if not refused and step_list:
            return steps
        if not refused and not missing:
            return steps
        detail = "; ".join(
            str(
                (step.get("label") if isinstance(step, dict) else None)
                or step
            )
            for step in refused[:6]
        )
        startup_log.log(
            "overtone-native: Timbre deploy_runtime 未完成 "
            f"refused={len(refused)} missing={missing} detail={detail or '-'}",
            "WARNING",
        )
        lowered_detail = detail.lower()
        if "choose distinct game, library and state directories" in lowered_detail:
            raise AppError(
                ErrorCode.OVERTONE_MOD_PROFILE,
                "游戏目录、Mod 库与模组组件数据目录存在重叠",
                context={"choose_library": True},
                hint="请将 Mod 库复制到游戏和 AppData 目录之外，再在 Mod 管理中选择新目录",
                detail=detail,
            )
        if "the mods folder" in lowered_detail and "is not there" in lowered_detail:
            raise AppError(
                ErrorCode.OVERTONE_MOD_PROFILE, "原 Mod 库目录已失效，请重新选择。",
                context={"choose_library": True}, detail=detail,
            )
        if "refresh the product plan" in lowered_detail:
            raise AppError(
                ErrorCode.MODE_ASSET_MISSING, "组件版本清单需要刷新",
                context={"runtime_update_required": True}, detail=detail,
            )
        has_permission_refusal = any(
            marker in lowered_detail
            for marker in ("拒绝访问", "os error 5", "access is denied", "permission")
        )
        if self._is_held_text(detail) and not has_permission_refusal:
            raise AppError(
                ErrorCode.MODE_ASSET_MISSING,
                "模组组件 仍在等待游戏进程关闭",
                hint="游戏刚退出，等 2 秒后再点开始游戏即可",
                detail=detail,
            )
        if self._is_occupant_text(detail) and not has_permission_refusal:
            raise AppError(
                ErrorCode.MODE_ASSET_MISSING,
                "Overtone 运行时文件被旧文件占用",
                hint=(
                    "关闭占用游戏目录的程序后重试；旧版 Overtone 文件已自动备份清理"
                ),
                detail=detail,
            )
        if refused and not has_permission_refusal:
            raise AppError(
                ErrorCode.MODE_ASSET_MISSING,
                "模组组件 已阻止运行时部署",
                hint=detail,
            )
        if on_status:
            on_status("模组组件 无法写入游戏目录，正在改由启动器管理员权限部署 ...")
        copied = self._deploy_runtime_with_launcher(on_status)
        next_missing = self._runtime_files_missing()
        if next_missing:
            raise AppError(
                ErrorCode.MODE_ASSET_MISSING,
                "Overtone 运行时部署不完整",
                hint="查看 startup.log 与游戏目录写权限",
                detail=f"仍缺失: {next_missing}",
            )
        fallback = {
            "id": "launcher-elevated-deploy",
            "label": "以管理员权限写入游戏目录：" + ", ".join(copied or []),
            "did": "Wrote",
        }
        return list(step_list) + [fallback]

    def _ensure_dlss5_extras(
        self, on_status: Callable[[str], None] | None = None
    ) -> list[str]:
        """Deploy Overtone's chained ReShade + DLSS5 NR files before launch."""
        store = self.asset_store
        if store is None:
            return []
        try:
            changed = store.ensure_overtone_extras()
        except AppError as exc:
            startup_log.log(
                f"overtone-dlss5: 部署 DLSS5 组件失败: {exc}", "WARNING"
            )
            if on_status:
                on_status(f"Overtone DLSS5 组件未部署：{exc.message}")
            return []
        except Exception as exc:  # noqa: BLE001
            startup_log.log(
                f"overtone-dlss5: 部署 DLSS5 组件异常: {exc}", "WARNING"
            )
            return []
        if changed and on_status:
            if all(item.startswith("-") for item in changed):
                on_status(
                    "Overtone 暂不加载 ReShade/DLSS5，已清理："
                    + ", ".join(item[1:] for item in changed[:6])
                )
            else:
                on_status("Overtone DLSS5 已准备：" + ", ".join(changed[:6]))
        return changed

    def native_deploy(
        self, on_status: Callable[[str], None] | None = None
    ) -> list[dict[str, object]]:
        self.native_provision(on_status)
        service = self.native_service()
        self._prepare_native_library(service)
        self.ensure_native_runtime_ready(on_status)
        try:
            steps = self._call_native_deploy(service, on_status)
        except TimbreError as exc:
            detail_text = str(exc)
            if "list of releases" in detail_text.lower() and "404" in detail_text:
                raise AppError(
                    ErrorCode.MODE_ASSET_MISSING, "旧组件的更新地址已失效",
                    context={"runtime_update_required": True}, detail=detail_text,
                ) from exc
            hint = "检查游戏目录权限，或重启启动器后重试"
            if self._is_held_text(detail_text):
                hint = "游戏进程刚退出，模组组件 仍在确认关闭；请等 2 秒后再点开始游戏"
            elif self._is_occupant_text(detail_text):
                hint = (
                    "游戏目录里的旧版/其他程序 Overtone 运行时文件阻挡了部署；"
                    "已尝试备份并清理，如仍失败请关闭占用程序后重启启动器"
                )
            elif "TimbreUnavailable" in detail_text or "超时或连接断开" in detail_text or "timed out" in detail_text.lower():
                hint = (
                    "模组组件 部署超时或连接断开（可能在联网补下缺失的运行时文件）；"
                    "请先点击顶栏「更新」补齐 Overtone 运行时，再重启启动器重试"
                )
            elif "no Wuthering Waves install is set" in detail_text:
                hint = (
                    "模组组件未识别到游戏安装目录：确认设置里的游戏根目录正确，"
                    "重启启动器后重试"
                )
            elif any(
                marker in detail_text
                for marker in ("Timbre", "Timbre 启动", "中权限", "explorer", "TimbreUnavailable")
            ):
                hint = (
                    "模组组件启动失败：查看 startup.log 的 "
                    "medium-process / timbre.log；如仍失败请重启启动器后重试"
                )
            raise AppError(
                ErrorCode.MODE_ASSET_MISSING,
                "Overtone 运行时部署失败",
                detail=detail_text,
                hint=hint,
            ) from exc
        steps = self._ensure_runtime_deployed(steps, on_status)
        self._ensure_dlss5_extras(on_status)
        lines = TimbreService.deploy_lines(steps)
        for line in lines:
            startup_log.log(f"overtone-native: {line}")
        if on_status and lines:
            on_status("模组组件 原生部署：" + lines[-1])
        return steps

    def native_remove_runtime(self) -> object:
        if not self.native_enabled():
            return None
        service = self.native_service()
        last_error: Exception | None = None
        for attempt in range(6):
            try:
                return service.remove_runtime()
            except TimbreCommandError as exc:
                last_error = exc
                if self._is_held_text(str(exc)) and attempt < 5:
                    time.sleep(0.5)
                    continue
                break
            except TimbreError as exc:
                last_error = exc
                break
        if last_error is not None:
            startup_log.log(
                f"overtone-native: remove_runtime 失败: {last_error}", "WARNING"
            )
        return None

    def native_check_updates(self) -> dict[str, object]:
        if not self.native_enabled():
            return {"error": "native backend disabled"}
        try:
            route = update_network.choose_network_route(force=True)
            startup_log.log(f"update-net: 更新检测网络预检 {route.describe()}")
            if not route.ok:
                startup_log.log(
                    "update-net: 网络不可用，无法连接更新服务器",
                    "WARNING",
                )
                return {
                    "error": "网络不可用，无法连接更新服务器",
                    "offline": True,
                }
            index_text, detail = update_network.fetch_release_index(route)
            if not index_text:
                startup_log.log(
                    f"update-net: 获取官方更新索引失败: {detail}", "WARNING"
                )
                return {
                    "error": f"无法获取更新索引：{detail}",
                    "offline": True,
                }
            latest_map = update_network.parse_latest_products(index_text)
            latest_timbre = latest_map.get("timbre") or ""
            latest_runtime = latest_map.get("runtime") or ""
            current_timbre = self.timbre_version()
            current_runtime = self.overtone_runtime_version(index_text)
            timbre_newer = bool(latest_timbre) and update_network.is_newer_version(
                latest_timbre, current_timbre
            )
            runtime_newer = bool(latest_runtime) and update_network.is_newer_version(
                latest_runtime, current_runtime
            )
            startup_log.log(
                "update-net: 官方索引最新 "
                f"Timbre={latest_timbre or '?'} Overtone={latest_runtime or '?'}，"
                f"本地 Timbre={current_timbre or '?'} "
                f"Overtone={current_runtime or '?'}"
                f"（{detail}）"
            )
            if timbre_newer or runtime_newer:
                version = latest_timbre if timbre_newer else latest_runtime
                if runtime_newer and update_network.is_newer_version(
                    latest_runtime, version
                ):
                    version = latest_runtime
                return {
                    "timbre": current_timbre,
                    "runtime": current_runtime,
                    "update": {
                        "version": version,
                        "timbre_latest": latest_timbre,
                        "runtime_latest": latest_runtime,
                        "timbre_newer": timbre_newer,
                        "runtime_newer": runtime_newer,
                        "product": "timbre" if timbre_newer else "runtime",
                        "source": "mirror-index",
                    },
                }
            return {
                "timbre": current_timbre or latest_timbre,
                "runtime": current_runtime or latest_runtime,
                "update": None,
            }
        except Exception as exc:  # noqa: BLE001
            startup_log.log(f"overtone-native: 检查更新失败: {exc}", "WARNING")
            return {"error": str(exc)}

    def native_install_update(self, on_progress=None) -> object:
        if not self.native_enabled():
            return None
        service = self.native_service()
        from . import update_network
        from .timbre_update import install_update_from_index

        try:
            route = update_network.choose_network_route(force=True)
            index_text = None
            detail = "网络不可用"
            if route.ok:
                index_text, detail = update_network.fetch_release_index(route, signed=True)
            if index_text:
                if on_progress is not None:
                    result = install_update_from_index(
                        service, index_text, route=route, progress=on_progress
                    )
                else:
                    result = install_update_from_index(
                        service, index_text, route=route
                    )
                if isinstance(result, dict):
                    runtime_version = str(
                        result.get("runtime_version") or ""
                    ).strip()
                    if runtime_version:
                        self._runtime_version_cache = runtime_version
                return result
            raise RuntimeError(detail or "未获得官方更新索引")
        except Exception as exc:
            startup_log.log(f"timbre-update: 组件更新失败: {exc}", "WARNING")
            raise AppError(
                ErrorCode.SWITCH_FAILED,
                "Overtone 组件更新未完成",
                detail=str(exc),
                hint="请检查网络和磁盘空间，然后在启动器内重试更新。",
            ) from exc

    def _launch_native(
        self,
        tier: str = "",
        extra_args: str = "",
        on_status: Callable[[str], None] | None = None,
        timeout: float = 180.0,
        direct: bool | None = None,
        follow_game: bool | None = None,
        _fallback_attempt: int = 0,
        _fallback_plan: list[tuple[str, bool]] | None = None,
    ) -> dict[str, object]:
        from .launcher import GAME_PROCESS, LaunchService

        running, process_name = LaunchService.is_game_running()
        if running:
            raise AppError(
                ErrorCode.GAME_RUNNING,
                f"游戏正在运行（{process_name}）",
                hint="关闭游戏后再启动",
            )
        try:
            clear_stale_dxgi_run_records()
        except Exception as exc:  # noqa: BLE001
            startup_log.log(
                f"overtone: 清理 dxgi-runs 记录失败（继续启动）: {exc}",
                "WARNING",
            )

        service = self.native_service()
        self.native_provision(on_status)
        self._prepare_native_library(service)
        if on_status:
            on_status("正在通过 原生后端检查运行时与档位 ...")

        tiers: dict | None = None
        try:
            tiers = service.play_tiers()
        except TimbreError as exc:
            startup_log.log(f"overtone-native: play_tiers 失败: {exc}", "WARNING")
            tiers = None
        chosen = ""
        if isinstance(tiers, dict):
            chosen = str(tiers.get("chosen") or "")
            if on_status and isinstance(tiers.get("tiers"), list):
                parts = []
                for item in tiers["tiers"]:
                    if isinstance(item, dict):
                        parts.append(f"{item.get('tier')}:{item.get('has')}")
                if parts:
                    on_status("模组组件 档位：" + " ".join(parts))
        requested = (tier or "").lower().strip()
        if requested not in TIERS:
            requested = ""
        user_set = bool(getattr(self.config, "resource_tier_user_set", False))
        if user_set and requested:
            selected = requested
        elif chosen in TIERS:
            selected = chosen
        else:
            selected = requested or "sd"
        explicit = user_set and bool(requested)
        fallback_enabled = bool(getattr(self.config, "overtone_tier_fallback", True))
        states = _tier_states(tiers)
        startup_log.log(f"overtone-native: 资源档位状态 {states}")

        def fallback(probe) -> bool:
            nonlocal selected, explicit, _fallback_attempt
            if not fallback_enabled or _fallback_attempt or _client_pids():
                return False
            alternative = _ready_alternative(probe, selected)
            if not alternative:
                return False
            message = (f"{selected.upper()} 资源未就绪，本次改用 {alternative.upper()}。"
                       "请在鸣潮官方启动器中更新原档位资源。")
            startup_log.log("overtone-native: " + message, "WARNING")
            if on_status:
                on_status(message)
            selected = alternative
            explicit = True
            _fallback_attempt += 1
            return True

        if (explicit and not getattr(self.config, "overtone_elevated_direct", False)
                and states.get(selected) in {"absent", "outdated", "stale", "missing"}):
            fallback(tiers)

        def play_with_tier_recovery():
            while True:
                try:
                    return service.play()
                except TimbreCommandError as exc:
                    if (exc.kind.lower() != "refused"
                            or "update this texture tier" not in exc.message.lower()):
                        raise
                    probe = tiers
                    if fallback_enabled and not _fallback_attempt:
                        try:
                            probe = service.play_tiers() or tiers
                        except TimbreError:
                            pass
                        if fallback(probe):
                            service.set_tier(selected)
                            continue
                    raise AppError(
                        ErrorCode.TIER_NOT_INSTALLED,
                        f"{selected.upper()} 画质资源需要更新",
                        hint="请打开鸣潮官方启动器更新对应画质资源，或选择已就绪的画质档位后重试。",
                        detail=exc.raw or str(exc),
                        context={"tier": selected, "states": _tier_states(probe)},
                    ) from exc
        startup_log.log(
            "overtone-native: 档位选择 "
            f"requested={requested or '-'} chosen={chosen or '-'} "
            f"selected={selected} explicit={explicit} user_set={user_set} "
            f"follow_game={bool(follow_game)}"
        )
        if explicit:
            try:
                service.set_tier(selected)
                startup_log.log(
                    f"overtone-native: keep_play_tier 已调用 tier={selected}"
                )
            except TimbreError as exc:
                raise AppError(
                    ErrorCode.SWITCH_FAILED,
                    "模组组件 原生设置画质档位失败",
                    detail=str(exc),
                ) from exc
        stop_direct = bool(
            getattr(self.config, "overtone_start_client_directly", False)
            if direct is None
            else direct
        )
        elevated_direct = bool(
            getattr(self.config, "overtone_elevated_direct", False)
        )
        if elevated_direct:
            startup_log.log(
                "overtone-native: 配置 overtone_elevated_direct=true，"
                "跳过 Timbre play_game，直接以管理员权限启动 Client"
            )
        if stop_direct:
            try:
                service.update_runtime_launcher(start_client_directly=True)
            except TimbreError as exc:
                startup_log.log(
                    f"overtone-native: 设置直启失败（继续默认封装启动）: {exc}",
                    "WARNING",
                )
        try:
            pre_launcher = service.runtime_launcher()
            startup_log.log(
                "overtone-native: runtime_launcher(启动前)="
                + json.dumps(pre_launcher, ensure_ascii=False, default=str)
            )
        except TimbreError as exc:
            startup_log.log(
                f"overtone-native: 读取启动前 runtime_launcher 失败: {exc}",
                "WARNING",
            )

        log_offset = (
            self.log_path.stat().st_size
            if self.log_path and self.log_path.is_file()
            else 0
        )
        if on_status:
            on_status("正在通过 原生后端部署并启动 Wuthering Waves ...")
        steps: object = None
        play_error: Exception | None = None
        self.ensure_native_runtime_ready(on_status)
        try:
            steps = self._call_native_deploy(service, on_status)
        except TimbreError as exc:
            play_error = exc
        if play_error is not None:
            detail_text = str(play_error)
            hint = "确认设置里的游戏根目录正确，或重启启动器后重试"
            if self._is_held_text(detail_text):
                hint = "游戏进程刚退出，模组组件 仍在确认关闭；请等 2 秒后再点开始游戏"
            elif self._is_occupant_text(detail_text):
                hint = (
                    "游戏目录里的旧版/其他程序 Overtone 运行时文件阻挡了部署；"
                    "已尝试备份并清理，如仍失败请关闭占用程序后重启启动器"
                )
            elif "TimbreUnavailable" in detail_text or "超时或连接断开" in detail_text or "timed out" in detail_text.lower():
                hint = (
                    "模组组件 部署超时或连接断开（可能在联网补下缺失的运行时文件）；"
                    "请先点击顶栏「更新」补齐 Overtone 运行时，再重启启动器重试"
                )
            elif "no Wuthering Waves install is set" in detail_text:
                hint = (
                    "模组组件未识别到游戏安装目录：确认设置里的游戏根目录正确，"
                    "重启启动器后重试"
                )
            raise AppError(
                ErrorCode.MODE_ASSET_MISSING,
                "Overtone 运行时部署失败",
                detail=detail_text,
                hint=hint,
            ) from play_error
        steps = self._ensure_runtime_deployed(steps, on_status)
        self._ensure_dlss5_extras(on_status)
        startup_log.log(
            "overtone-native: 调用 play_game deploy_steps="
            + json.dumps(steps, ensure_ascii=False, default=str)[:2000]
        )
        try:
            play_result = None
            for play_attempt in range(3):
                try:
                    if elevated_direct:
                        _ensure_game_process_watch()
                        play_result = self._start_client_elevated(
                            selected, follow_game
                        )
                        startup_log.log(
                            "overtone-native: 提权直启(已保存配置) 返回="
                            + json.dumps(
                                play_result,
                                ensure_ascii=False,
                                default=str,
                            )[:2000]
                        )
                    else:
                        play_result = play_with_tier_recovery()
                        startup_log.log(
                            "overtone-native: play_game 返回="
                            + json.dumps(
                                play_result,
                                ensure_ascii=False,
                                default=str,
                            )[:2000]
                        )
                    break
                except TimbreCommandError as play_exc:
                    text = str(play_exc)
                    if (
                        not elevated_direct
                        and "os error 5" in text.lower()
                        and any(
                            isinstance(step, dict)
                            and step.get("id") == "launcher-elevated-deploy"
                            for step in (steps or [])
                        )
                        and not _client_pids()
                        and not self._runtime_files_missing()
                    ):
                        elevated_direct = True
                        _ensure_game_process_watch()
                        play_result = self._start_client_elevated(selected, follow_game)
                        break
                    if play_attempt < 2 and self._is_held_text(text):
                        startup_log.log(
                            "overtone-native: play_game 遇到 target is held，"
                            f"等待后重试 ({play_attempt + 1}/3)",
                            "WARNING",
                        )
                        time.sleep(0.6)
                        continue
                    if play_attempt < 2 and self._is_occupant_text(text):
                        cleared = False
                        for path in self._blocking_runtime_paths(
                            error_text=text
                        ):
                            cleared = (
                                self._clear_blocking_runtime_file(
                                    path, "play_game occupant_changed"
                                )
                                or cleared
                            )
                        if cleared:
                            startup_log.log(
                                "overtone-native: play_game 遇到 "
                                "occupant_changed，重新部署运行时后重试",
                                "WARNING",
                            )
                            steps = self._call_native_deploy(
                                service, on_status
                            )
                            steps = self._ensure_runtime_deployed(
                                steps, on_status
                            )
                            self._ensure_dlss5_extras(on_status)
                            time.sleep(0.2)
                            continue
                    raise
            _ensure_game_process_watch()
        except TimbreUnavailable as exc:
            raise AppError(
                ErrorCode.GAME_START_TIMEOUT,
                "启动游戏失败（模组组件 原生连接中断）",
                detail=str(exc),
            ) from exc
        except TimbreCommandError as exc:
            raise AppError(
                ErrorCode.GAME_START_TIMEOUT,
                f"模组组件 原生启动失败：{exc.message}",
                detail=exc.raw or str(exc),
                context=exc.to_dict(),
            ) from exc

        if on_status:
            on_status("已请求启动，等待 Client-Win64-Shipping.exe ...")
        started, pid = _wait_native_game_process(timeout)
        if not started:
            if elevated_direct:
                startup_log.log(
                    "overtone-native: 已保存的提权直启未等到游戏进程，"
                    "清除该配置以便下次回退",
                    "WARNING",
                )
                self._forget_elevated_direct()
            raise AppError(
                ErrorCode.GAME_START_TIMEOUT,
                "游戏未在限定时间内启动",
                hint="确认 UAC 已允许；也可先打开一次官方启动器",
                detail=f"native deploy steps={TimbreService.deploy_lines(steps)}",
            )
        _log_game_process_snapshot(f"after_play pid={pid}")
        if on_status:
            on_status("游戏已启动，等待 Overtone 日志 ...")
        run: dict[str, str] | None = _wait_launch_run(
            self.log_path, log_offset, 45.0
        )

        if elevated_direct:
            churn, churn_pids = _detect_client_restart_loop(pid, 2.5)
            startup_log.log(
                f"overtone-native: 提权直启(已保存配置)早期检查 pid={pid} "
                f"churn={churn} pids={churn_pids}"
            )
            if churn:
                startup_log.log(
                    "overtone-native: 已保存的提权直启仍反复重启，"
                    "清除该配置以便下次回退到 Timbre 启动流程",
                    "WARNING",
                )
                _log_game_process_snapshot(f"elevated_saved_loop pid={pid}")
                self._forget_elevated_direct()
                raise AppError(
                    ErrorCode.GAME_START_TIMEOUT,
                    "提权直启后客户端仍反复重启，未能进入游戏",
                    hint="请导出诊断包查看 startup.log / overtone.log",
                    detail=f"elevated pids={churn_pids}",
                )
            stop_direct = True
        elif stop_direct:
            churn, churn_pids = False, [pid] if pid else []
        else:
            churn, churn_pids = _detect_client_restart_loop(pid, 2.5)
            startup_log.log(
                f"overtone-native: 启动早期检查 pid={pid} "
                f"churn={churn} pids={churn_pids}"
            )
        if churn:
            from .process_guard import ProcessGuard

            startup_log.log(
                "overtone-native: 检测到 wrapper 启动后客户端反复重启/退出 "
                f"（pids={churn_pids}），改用直启客户端 "
                "start_client_directly=true 重试",
                "WARNING",
            )
            if on_status:
                on_status("检测到客户端反复重启，正在改用直启模式重试 ...")
            _log_game_process_snapshot(f"wrapper_loop pid={pid}")
            _wait_pid_gone(pid, 3.5)
            _log_game_process_snapshot("wrapper_loop_after_wait")
            try:
                guard = ProcessGuard()
                stopped: list[int] = []
                for _ in range(10):
                    stopped += guard.stop()
                    if guard.wait_stopped(1.0):
                        break
                startup_log.log(
                    "overtone-native: 已结束反复重启的游戏进程 "
                    f"{sorted(set(stopped))}"
                )
            except Exception as exc:  # noqa: BLE001
                startup_log.log(
                    f"overtone-native: 结束旧游戏进程失败: {exc}",
                    "WARNING",
                )
            try:
                direct_state = service.update_runtime_launcher(
                    start_client_directly=True
                )
                stop_direct = True
                startup_log.log(
                    "overtone-native: 已设置 start_client_directly=true "
                    + json.dumps(direct_state, ensure_ascii=False, default=str)
                )
            except TimbreError as exc:
                raise AppError(
                    ErrorCode.GAME_START_TIMEOUT,
                    "切换直启客户端失败",
                    detail=str(exc),
                ) from exc
            log_offset = (
                self.log_path.stat().st_size
                if self.log_path and self.log_path.is_file()
                else 0
            )
            try:
                for attempt in range(20):
                    try:
                        play_result = play_with_tier_recovery()
                        break
                    except TimbreCommandError as exc:
                        if attempt == 19 or not self._is_held_text(exc) or _client_pids():
                            raise
                        time.sleep(0.6)
                startup_log.log(
                    "overtone-native: 直启 play_game 返回="
                    + json.dumps(
                        play_result, ensure_ascii=False, default=str
                    )[:2000]
                )
            except TimbreUnavailable as exc:
                raise AppError(
                    ErrorCode.GAME_START_TIMEOUT,
                    "直启客户端失败（模组组件 原生连接中断）",
                    detail=str(exc),
                ) from exc
            except TimbreCommandError as exc:
                raise AppError(
                    ErrorCode.GAME_START_TIMEOUT,
                    f"直启客户端失败：{exc.message}",
                    detail=exc.raw or str(exc),
                ) from exc
            started, pid = _wait_native_game_process(timeout)
            if not started:
                raise AppError(
                    ErrorCode.GAME_START_TIMEOUT,
                    "直启后游戏未在限定时间内启动",
                    hint="请导出诊断包查看 startup.log / overtone.log",
                    detail=f"direct pids={_client_pids()}",
                )
            _log_game_process_snapshot(f"after_direct pid={pid}")
            if on_status:
                on_status("直启客户端已启动，等待 Overtone 日志 ...")
            run = _wait_launch_run(self.log_path, log_offset, 45.0)
            churn2, churn_pids2 = _detect_client_restart_loop(pid, 2.5)
            startup_log.log(
                f"overtone-native: 直启早期检查 pid={pid} "
                f"churn={churn2} pids={churn_pids2}"
            )
            if churn2:
                startup_log.log(
                    "overtone-native: 直启后仍检测到客户端反复重启",
                    "WARNING",
                )
                _log_game_process_snapshot(f"direct_loop pid={pid}")
                _wait_pid_gone(pid, 3.5)
                _log_game_process_snapshot("direct_loop_after_wait")
                try:
                    guard = ProcessGuard()
                    stopped = []
                    for _ in range(10):
                        stopped += guard.stop()
                        if guard.wait_stopped(1.0):
                            break
                    startup_log.log(
                        "overtone-native: 已结束直启循环的游戏进程 "
                        f"{sorted(set(stopped))}"
                    )
                except Exception as exc:  # noqa: BLE001
                    startup_log.log(
                        f"overtone-native: 结束直启循环进程失败: {exc}",
                        "WARNING",
                    )
                elevated_args = ["-dx12"]
                if not follow_game:
                    elevated_args.append(f"-krqlv={selected}")
                log_offset = (
                    self.log_path.stat().st_size
                    if self.log_path and self.log_path.is_file()
                    else 0
                )
                if on_status:
                    on_status("检测到直启仍循环，正在以管理员权限直接启动客户端 ...")
                play_result = self._start_client_elevated(
                    selected, follow_game
                )
                started, pid = _wait_native_game_process(timeout)
                if not started:
                    raise AppError(
                        ErrorCode.GAME_START_TIMEOUT,
                        "提权直启后游戏未在限定时间内启动",
                        hint="请导出诊断包查看 startup.log / overtone.log",
                        detail=f"elevated pids={_client_pids()}",
                    )
                _log_game_process_snapshot(f"after_elevated pid={pid}")
                run = _wait_launch_run(self.log_path, log_offset, 45.0)
                churn3, churn_pids3 = _detect_client_restart_loop(pid, 2.5)
                startup_log.log(
                    f"overtone-native: 提权直启早期检查 pid={pid} "
                    f"churn={churn3} pids={churn_pids3}"
                )
                if churn3:
                    startup_log.log(
                        "overtone-native: 提权直启后仍检测到客户端反复重启",
                        "ERROR",
                    )
                    raise AppError(
                        ErrorCode.GAME_START_TIMEOUT,
                        "提权直启后客户端仍反复重启，未能进入游戏",
                        hint="请导出诊断包查看 startup.log / overtone.log",
                        detail=f"elevated pids={churn_pids3}",
                    )
                startup_log.log(
                    "overtone-native: 提权直启客户端稳定，继续启动流程"
                )
                stop_direct = True
                self._remember_elevated_direct()

        if on_status:
            if run:
                on_status(f"Overtone {run['version']} 已注入（PID {run['pid']}）")
            else:
                on_status("游戏已启动；overtone.log 暂未写入 run 记录")

        try:
            launcher_state = service.runtime_launcher()
        except TimbreError:
            launcher_state = {}
        startup_log.log(
            "overtone-native: runtime_launcher(启动后)="
            + json.dumps(launcher_state, ensure_ascii=False, default=str)
        )
        startup_log.log(
            f"overtone-native: launch_result pid={pid} run="
            + json.dumps(run, ensure_ascii=False)
        )
        launch_args = str(launcher_state.get("launch_arguments") or "")
        return {
            "mode": "overtone",
            "pid": pid,
            "arguments": launch_args.split() if launch_args else [],
            "cwd": str(self.game.root),
            "exe": str(self.game.exe),
            "tier": selected,
            "tier_arg": "" if not explicit and not launch_args else (
                f"-krqlv={selected}" if explicit else launch_args
            ),
            "follow_game": bool(follow_game),
            "fallback_attempt": _fallback_attempt,
            "direct": stop_direct,
            "overtone_version": run["version"] if run else "",
            "overtone_log": str(self.log_path) if self.log_path else "",
            "log_line": run["line"] if run else "",
            "mods": None,
            "library": None,
            "intake": None,
            "bridge_pid": None,
            "native": True,
            "deploy_steps": steps if isinstance(steps, list) else [],
            "play_result": play_result,
        }

    def _installed_tiers(self) -> set[str]:
        """``Client/Content/{UHD,HD,SD}`` 里实际存在的那几档。"""
        content = getattr(self.game, "content_dir", None)
        if content is None:
            return set()
        base = Path(content)
        return {name for name in TIERS if (base / name.upper()).is_dir()}

    # ------------------------------------------------------------------ checks
    def deployed_files(self) -> dict[str, Path]:
        win64 = Path(self.game.win64)
        return {name: win64 / name for name in OVERTONE_WIN64_FILES}

    def verify(self) -> list[str]:
        problems: list[str] = []
        official = bool(getattr(self.config, "overtone_official", False))
        pins = {OVERTONE_DEPLOYED[src]: pin for src, pin in OVERTONE_PINS.items()}
        for name, path in self.deployed_files().items():
            if not path.is_file():
                problems.append(f"缺失：{path}")
                continue
            if official:
                # The payload is whatever the official Timbre last staged and
                # deployed; its hashes move with every official release.
                continue
            expected = pins.get(name)
            if expected and sha256_file(path).lower() != expected.lower():
                problems.append(f"哈希不一致：{path}")
        return problems

    def status(self) -> OvertoneStatus:
        problems = self.verify()
        payload = ""
        try:
            payload = str(
                find_payload_dir(
                    getattr(self.config, "overtone_payload", "") or None,
                    None,
                )
            )
        except AppError:
            payload = ""
        version = OVERTONE_VERSION
        if bool(getattr(self.config, "overtone_official", False)):
            version = (
                runtime_version(self.deployed_files().get("dxgi.dll"))
                or "official"
            )
        return OvertoneStatus(
            deployed=not problems,
            payload=payload,
            version=version,
            problems=problems,
        )

    # ------------------------------------------------------------------ launch
    def _auto_intake(
        self,
        library_info: dict[str, object] | None,
        on_status: Callable[[str], None] | None = None,
    ) -> dict[str, object] | None:
        """Run Timbre before the game when a new Mod has no description.

        JASM/XXMI install 3DMigoto folders; Overtone only lists what Timbre
        described.  The portable release ships Timbre in ``payload\\timbre``,
        so the user does not need to find or configure it.  One attempt per
        Mod revision: helper folders Timbre cannot describe are remembered in
        ``intake_state`` and do not add a Timbre start to every launch.
        """
        if bool(getattr(self.config, "overtone_official", False)):
            # Follow-official: the official Timbre owns the description
            # generation, and the launcher does not ship that build.  New Mods
            # are imported by Timbre itself, or by the manual Mod-window
            # import with the official timbre.exe configured.
            startup_log.log("overtone: 官方托管模式，跳过启动器自动导入")
            return None
        if not bool(getattr(self.config, "overtone_auto_intake", True)):
            return None
        if not bool(getattr(self.config, "overtone_sync_mods", True)):
            return None
        if not isinstance(library_info, dict):
            startup_log.log("overtone: 自动导入跳过（没有库信息）", "WARNING")
            return None
        library = str(library_info.get("library") or "")
        if not library:
            startup_log.log(
                "overtone: 自动导入跳过（" + str(library_info.get("error") or library_info.get("note") or "库目录为空") + "）",
                "WARNING",
            )
            return None
        try:
            from .overtone_import import (
                find_timbre,
                pending_undescribed,
                run_intake,
                timbre_running,
            )
            from .overtone_mods import MOD_TOML, upgrade_legacy_descriptions

            try:
                upgraded = upgrade_legacy_descriptions(library)
                if upgraded:
                    startup_log.log(
                        f"overtone: 自动导入前升级旧格式描述 {len(upgraded)} 个: "
                        + ", ".join(
                            f"{path.name}({old}->98)"
                            for path, old in upgraded[:6]
                        )
                    )
            except Exception as exc:  # noqa: BLE001
                startup_log.log(
                    f"overtone: 升级旧格式描述失败: {exc}", "WARNING"
                )
            pending = pending_undescribed(Path(library), self.intake_state)
            startup_log.log(
                f"overtone: 自动导入检查 库={library} 未描述={len(pending)}"
                + (": " + ", ".join(path.name for path in pending[:8]) if pending else "")
            )
            if not pending:
                return None
            exe = find_timbre(
                getattr(self.config, "timbre_exe", "") or None, self.timbre_dir
            )
            if exe is None:
                note = (
                    f"发现 {len(pending)} 个 Mod 未描述；便携包缺少 "
                    "payload\\timbre\\timbre.exe，跳过自动导入"
                )
                startup_log.log(f"overtone: {note}", "WARNING")
                if on_status:
                    on_status(note)
                return {"error": note, "pending": [path.name for path in pending]}
            if on_status:
                on_status(
                    f"发现 {len(pending)} 个 Mod 未描述，正在自动运行 Timbre 导入"
                    "（首次 10–60 秒）..."
                )
            report = run_intake(
                self.config,
                restart=timbre_running(),
                timeout=120.0,
                bundled=self.timbre_dir,
                state_path=self.intake_state,
                close_after=True,
                wait=30.0,
            )
            startup_log.log(
                "overtone: 自动导入结果 "
                f"timbre={report.timbre or '-'} 新描述={len(report.newly_described)} "
                f"仍缺={len(report.after_undescribed)} 用时={report.waited_ms}ms"
                + (f" 错误={report.error}" if report.error else "")
            )
            if on_status:
                on_status(report.summary())
            disabled = [
                path.name
                for path in pending
                if path.name.upper().startswith("DISABLED")
                and (path / MOD_TOML).is_file()
            ]
            if disabled:
                # Imported, but the folder prefix keeps it out of the profile,
                # so Overtone will not draw it until the user enables it.
                startup_log.log(
                    "overtone: 新 Mod 已入库但文件夹带 DISABLED_ 前缀，"
                    "Overtone 不会画；在「Mod 管理」里启用: "
                    + ", ".join(disabled[:8])
                )
                if on_status:
                    on_status(
                        f"{len(disabled)} 个新 Mod 已导入，但文件夹仍是 DISABLED_ "
                        "前缀：在「Mod 管理」里启用后 Overtone 才会绘制"
                    )
            return report.to_dict()
        except Exception as exc:  # a failed import must not block the launch
            startup_log.log(f"overtone: 自动 Timbre 导入失败: {exc}", "WARNING")
            if on_status:
                on_status(f"自动 Timbre 导入失败（不影响启动）：{exc}")
            return {"error": str(exc)}

    def _start_bridge(
        self,
        pid: int | None,
        library_info: dict[str, object] | None,
        on_status: Callable[[str], None] | None = None,
    ) -> int | None:
        """Spawn the detached hot-reload bridge for this game session."""
        if not bool(getattr(self.config, "overtone_bridge", True)):
            return None
        library = ""
        if isinstance(library_info, dict):
            library = str(library_info.get("library") or "")
        if not library:
            library = str(getattr(self.config, "overtone_library", "") or "")
        if not library:
            try:
                from .overtone_mods import OvertoneModLibrary

                discovered = OvertoneModLibrary.discover(
                    self.config,
                    wwmi_dir=getattr(self.config, "wwmi_dir", "") or None,
                )
                if discovered is not None:
                    library = str(discovered.root)
            except Exception:
                library = ""
        if not library:
            startup_log.log("overtone: 热更新桥接跳过（没有库目录）", "WARNING")
            return None
        try:
            from .overtone_bridge import bridge_is_running, spawn_bridge

            if bridge_is_running(Path(library)):
                startup_log.log("overtone: 热更新桥接已在运行，跳过重复启动")
                return None
            bridge_pid = spawn_bridge(
                Path(library),
                int(pid or 0),
                str(self.game.root),
                state_path=self.intake_state,
                cache_root=self.cache_root,
                timbre_dir=self.timbre_dir,
                interval_ms=int(
                    getattr(self.config, "overtone_bridge_interval_ms", 400) or 400
                ),
                intake_timeout=float(
                    getattr(self.config, "overtone_intake_timeout_s", 180) or 180
                ),
                idle_hours=float(
                    getattr(self.config, "overtone_bridge_idle_hours", 12.0) or 12.0
                ),
            )
        except Exception as exc:
            startup_log.log(f"overtone: 热更新桥接启动失败: {exc}", "WARNING")
            return None
        if bridge_pid:
            startup_log.log(
                f"overtone: 热更新桥接已启动 pid={bridge_pid} library={library}"
            )
            if on_status:
                on_status("热更新桥接已启动：JASM 浮窗的增删勾选会直接同步到 Overtone")
        return bridge_pid

    def launch(
        self,
        tier: str = "",
        extra_args: str = "",
        on_status: Callable[[str], None] | None = None,
        timeout: float = 180.0,
        direct: bool | None = None,
        follow_game: bool | None = None,
        _fallback_attempt: int = 0,
        _fallback_plan: list[tuple[str, bool]] | None = None,
    ) -> dict[str, object]:
        if self.native_enabled():
            return self._launch_native(
                tier=tier,
                extra_args=extra_args,
                on_status=on_status,
                timeout=timeout,
                direct=direct,
                follow_game=follow_game,
                _fallback_attempt=_fallback_attempt,
                _fallback_plan=_fallback_plan,
            )
        from .launcher import (
            ERROR_CANCELLED,
            GAME_PROCESS,
            WRAPPER_PROCESS,
            LaunchService,
            shell_execute_runas,
        )

        if follow_game is None:
            follow_game = bool(
                getattr(self.config, "overtone_follow_game_tier", False)
            )

        running, process_name = LaunchService.is_game_running()
        if running:
            raise AppError(
                ErrorCode.GAME_RUNNING,
                f"游戏正在运行（{process_name}）",
                hint="关闭游戏后再启动",
            )
        try:
            clear_stale_dxgi_run_records()
        except Exception as exc:  # noqa: BLE001
            startup_log.log(
                f"overtone: 清理 dxgi-runs 记录失败（继续启动）: {exc}",
                "WARNING",
            )

        # A clean PC has no %APPDATA%\Overtone\settings.ini (Timbre writes it),
        # so Overtone would start with no library and draw nothing.  Point it
        # at this launcher's Mods folder and create an empty profile; never
        # overwrite a valid Timbre-managed library.
        library_info: dict[str, object] | None = None
        wwmi_dir = getattr(self.config, "wwmi_dir", "") or ""
        wwmi_mods = Path(wwmi_dir) / "Mods" if wwmi_dir else None
        jasm_mods = None
        try:
            from .overtone_import import jasm_mods_dir
            from .overtone_mods import iter_mod_roots

            candidate = jasm_mods_dir()
            if candidate is not None and iter_mod_roots(candidate):
                jasm_mods = candidate
        except Exception:
            jasm_mods = None
        preferred = jasm_mods or wwmi_mods
        if preferred is not None:
            try:
                managed = list(self.managed_mods)
                if wwmi_mods is not None:
                    managed.append(wwmi_mods)
                library_info = ensure_overtone_library(
                    preferred,
                    Path(self.game.root),
                    managed_mods=managed,
                    official=bool(
                        getattr(self.config, "overtone_official", False)
                    ),
                )
                if on_status:
                    on_status(
                        f"Overtone 库：{library_info.get('total', 0)} 个 Mod，"
                        f"{library_info.get('described', 0)} 个已描述"
                    )
                    if jasm_mods is not None:
                        on_status(f"Overtone 库使用 JASM 的 Mods：{jasm_mods}")
                    note = str(library_info.get("note") or "")
                    if note:
                        on_status(note)
                startup_log.log(
                    "overtone: 库="
                    f"{library_info.get('library')} "
                    f"total={library_info.get('total')} "
                    f"described={library_info.get('described')}"
                    + (
                        f" note={library_info.get('note')}"
                        if library_info.get("note")
                        else ""
                    )
                )
            except Exception as exc:
                startup_log.log(f"overtone: 库初始化失败: {exc}", "WARNING")
                library_info = {"error": str(exc)}
        else:
            library_info = {"note": "未配置 WWMI 目录，也没有找到 JASM 的 Mods"}

        problems = self.verify()
        if problems:
            raise AppError(
                ErrorCode.MODE_ASSET_MISSING,
                "Overtone 文件未部署完整",
                hint="先切换到 Overtone 模式（部署 5 个文件）再启动",
                context={"problems": problems[:8]},
            )

        # One-click setup: a new JASM/XXMI Mod has no overtone.mod.toml until
        # Timbre takes the library in.  Run the bundled Timbre before the game
        # starts, then refresh the counts so the sync below sees the new ids.
        intake_info: dict[str, object] | None = None
        intake_info = self._auto_intake(library_info, on_status)
        if intake_info is not None and preferred is not None:
            try:
                managed = list(self.managed_mods)
                if wwmi_mods is not None:
                    managed.append(wwmi_mods)
                library_info = ensure_overtone_library(
                    preferred,
                    Path(self.game.root),
                    managed_mods=managed,
                    official=bool(
                        getattr(self.config, "overtone_official", False)
                    ),
                )
                if on_status:
                    on_status(
                        f"Overtone 库：{library_info.get('total', 0)} 个 Mod，"
                        f"{library_info.get('described', 0)} 个已描述"
                    )
                startup_log.log(
                    "overtone: 导入后 库="
                    f"{library_info.get('library')} "
                    f"total={library_info.get('total')} "
                    f"described={library_info.get('described')}"
                )
            except Exception as exc:
                startup_log.log(f"overtone: 刷新库计数失败: {exc}", "WARNING")
                if on_status:
                    on_status(f"刷新 Overtone 库计数失败（不影响启动）：{exc}")

        # Overtone draws whatever overtone.profile.toml lists, not the
        # DISABLED_ folder prefix 3DMigoto honours.  Reconcile the profile
        # from the folder prefixes first so JASM / XXMI / manual renames take
        # effect in Overtone too.  A broken profile must not block the launch.
        mod_sync: dict[str, object] | None = None
        if bool(getattr(self.config, "overtone_sync_mods", True)):
            try:
                from .overtone_mods import sync_overtone_mods

                report = sync_overtone_mods(
                    self.config,
                    wwmi_dir=getattr(self.config, "wwmi_dir", "") or None,
                )
                mod_sync = report.to_dict()
                startup_log.log(
                    "overtone: profile 同步 "
                    f"写入={report.written} 激活={report.active}/{report.total} "
                    f"启用={report.enabled} 已描述={report.converted}"
                    + (f" 跳过={report.skipped}" if report.skipped else "")
                )
                if report.converted and report.active == 0:
                    startup_log.log(
                        "overtone: 已描述的 Mod 全部被停用或不在 profile 里，"
                        "Overtone 不会画任何 Mod；检查 DISABLED_ 前缀",
                        "WARNING",
                    )
                if on_status:
                    on_status(report.summary())
            except Exception as exc:
                mod_sync = {"error": str(exc)}
                if on_status:
                    on_status(f"Mod 状态同步失败（不影响启动）：{exc}")

        selected = (tier or detect_installed_tier(self.game)).lower()
        if selected not in TIERS:
            selected = detect_installed_tier(self.game)
        arguments = build_overtone_args(selected, extra_args, follow_game=follow_game)
        if _fallback_plan is None:
            _fallback_plan = tier_fallback_plan(selected, self._installed_tiers())

        if direct is None:
            direct = bool(getattr(self.config, "overtone_start_client_directly", False))
        if direct:
            exe = Path(self.game.win64) / "Client-Win64-Shipping.exe"
            cwd = Path(self.game.win64)
        else:
            exe = Path(self.game.exe)
            cwd = Path(self.game.root)
        if not exe.is_file():
            raise AppError(
                ErrorCode.GAME_NOT_FOUND,
                f"启动目标不存在：{exe}",
                hint="检查游戏目录是否完整",
            )

        offset = self.log_path.stat().st_size if self.log_path and self.log_path.is_file() else 0
        if on_status:
            on_status(
                f"Overtone DX12：{'直接启动客户端' if direct else '启动 Wuthering Waves.exe'}"
                f"，参数 {' '.join(arguments)}"
            )
        try:
            result = shell_execute_runas(exe, arguments, cwd)
        except OSError as exc:
            raise AppError(
                ErrorCode.GAME_NOT_FOUND,
                "启动游戏失败",
                hint="检查游戏目录和启动参数",
                detail=str(exc),
            ) from exc

        if result <= 32:
            if result == ERROR_CANCELLED or result == 5:
                raise AppError(
                    ErrorCode.ELEVATION_REQUIRED,
                    "启动游戏需要管理员权限，UAC 已取消",
                    hint="再次点击启动，并在 UAC 弹窗中选择“是”",
                    detail=f"ShellExecuteW={result}",
                )
            raise AppError(
                ErrorCode.GAME_NOT_FOUND,
                "启动游戏失败",
                hint="检查游戏目录、权限和启动参数",
                detail=f"ShellExecuteW={result} arguments={arguments}",
            )

        if on_status:
            on_status("已请求启动，等待 Client-Win64-Shipping.exe ...")
        started_at = time.monotonic()
        deadline = started_at + timeout
        wrapper_seen = False
        wrapper_gone_at: float | None = None
        started = False
        while time.monotonic() < deadline:
            names = LaunchService._process_names()
            if GAME_PROCESS in names:
                started = True
                break
            if WRAPPER_PROCESS in names:
                wrapper_seen = True
                wrapper_gone_at = None
            elif wrapper_seen:
                if wrapper_gone_at is None:
                    wrapper_gone_at = time.monotonic()
                elif time.monotonic() - wrapper_gone_at > 20.0:
                    break
            elif time.monotonic() - started_at > 90.0:
                break
            time.sleep(1.0)

        if not started:
            raise AppError(
                ErrorCode.GAME_START_TIMEOUT,
                "游戏未在限定时间内启动",
                hint="确认 UAC 已允许；也可先用官方启动器启动一次",
                detail=f"arguments={arguments}",
            )

        pid = None
        for process in psutil.process_iter(["name", "pid"]):
            try:
                if (process.info.get("name") or "").lower() == GAME_PROCESS:
                    pid = process.info.get("pid")
                    break
            except Exception:
                continue

        # Start the hot-reload bridge as soon as the game exists.  It is
        # detached from this window, so closing the launcher does not stop
        # JASM-overlay toggles from reaching Overtone.
        bridge_pid = self._start_bridge(pid, library_info, on_status)

        if on_status:
            on_status("游戏已启动，等待 Overtone 日志 ...")
        run: dict[str, str] | None = None
        log_deadline = time.monotonic() + 45.0
        while time.monotonic() < log_deadline:
            text, _ = read_new_log(self.log_path, offset)
            if text:
                run = parse_run_line(text)
                if run:
                    break
            time.sleep(0.5)

        if on_status:
            if run:
                on_status(f"Overtone {run['version']} 已注入（PID {run['pid']}）")
            else:
                on_status("游戏已启动；overtone.log 暂未写入 run 记录")

        payload: dict[str, object] = {
            "mode": "overtone",
            "pid": pid,
            "arguments": arguments,
            "cwd": str(cwd),
            "exe": str(exe),
            "tier": selected,
            "tier_arg": "" if follow_game else f"-krqlv={selected}",
            "follow_game": follow_game,
            "fallback_attempt": _fallback_attempt,
            "direct": direct,
            "overtone_version": run["version"] if run else "",
            "overtone_log": str(self.log_path) if self.log_path else "",
            "log_line": run["line"] if run else "",
            "mods": mod_sync,
            "library": library_info,
            "intake": intake_info,
            "bridge_pid": bridge_pid,
        }
        self._schedule_tier_fallback(
            pid,
            extra_args,
            direct,
            on_status,
            started_at,
            _fallback_attempt,
            list(_fallback_plan),
        )
        return payload

    # ------------------------------------------------------------------
    # 资源档位崩溃自愈
    # ------------------------------------------------------------------
    CRASH_WINDOW_S = 120.0
    MAX_WAIT_S = 900.0
    TIER_FALLBACK_LIMIT = 2

    def _schedule_tier_fallback(
        self,
        pid: int | None,
        extra_args: str,
        direct: bool | None,
        on_status: Callable[[str], None] | None,
        started_at: float,
        attempt: int,
        plan: list[tuple[str, bool]],
    ) -> None:
        """Start the crash watcher for this launch (one daemon thread)."""
        if not pid:
            return
        if not bool(getattr(self.config, "overtone_tier_fallback", True)):
            return
        if attempt >= min(len(plan), self.TIER_FALLBACK_LIMIT):
            return
        thread = threading.Thread(
            target=self._watch_tier_crash,
            args=(pid, extra_args, direct, on_status, started_at, attempt, plan),
            name="overtone-tier-fallback",
            daemon=True,
        )
        thread.start()

    def _watch_tier_crash(
        self,
        pid: int,
        extra_args: str,
        direct: bool | None,
        on_status: Callable[[str], None] | None,
        started_at: float,
        attempt: int,
        plan: list[tuple[str, bool]],
    ) -> None:
        """Wait for the game to exit; retry with the next tier on the atlas crash."""
        from .launcher import LaunchService

        try:
            psutil.Process(pid).wait()
        except psutil.Error:
            return
        waited = time.monotonic() - started_at
        # 崩溃对话框可能被晾很久；用日志里的时间戳判断，而不是进程寿命。
        if waited > self.MAX_WAIT_S:
            return
        try:
            text = read_kuro_log(client_log_path(self.game.root))
        except OSError as exc:
            startup_log.log(f"overtone: 读不到 Client.log，跳过自动换档: {exc}", "WARNING")
            return
        crash = detect_tier_asset_crash(text)
        if crash is None:
            return
        if crash.elapsed_s is not None:
            if crash.elapsed_s > self.CRASH_WINDOW_S:
                return
        elif waited > self.CRASH_WINDOW_S:
            return
        elapsed = crash.elapsed_s if crash.elapsed_s is not None else waited
        if attempt >= min(len(plan), self.TIER_FALLBACK_LIMIT):
            startup_log.log(
                "overtone: 所有档位都试过了仍崩溃，请导出诊断包", "WARNING"
            )
            return
        next_tier, next_follow = plan[attempt]
        label = "跟随游戏" if next_follow else next_tier.upper()
        startup_log.log(
            f"overtone: 启动 {elapsed:.0f}s 后在 UI 图集缺失处崩溃"
            f"（{crash.summary()}），自动改用档位={label} 重试"
        )
        if on_status:
            on_status(f"检测到资源档位崩溃，自动换成「{label}」重试 ...")
        # 让旧进程（含 Wuthering Waves.exe）和旧桥接彻底退出后再起。
        for _ in range(30):
            try:
                running, _name = LaunchService.is_game_running()
            except Exception:
                running = False
            if not running:
                break
            time.sleep(1.0)
        time.sleep(2.0)
        try:
            self.launch(
                tier=next_tier,
                extra_args=extra_args,
                on_status=on_status,
                direct=direct,
                follow_game=next_follow,
                _fallback_attempt=attempt + 1,
                _fallback_plan=plan,
            )
        except Exception as exc:  # 自愈失败不能把启动器带崩
            startup_log.log(f"overtone: 自动换档重试失败: {exc}", "WARNING")
            if on_status:
                on_status(f"自动换档重试失败：{exc}")
