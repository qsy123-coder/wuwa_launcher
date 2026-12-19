"""Keep a copy of every Mod's Overtone description.

JASM re-extracts a Mod when it toggles it (and writes ``JASM_Menu`` assets
into it).  That can remove ``overtone.mod.toml`` and ``.overtone``: Overtone
then logs "... is selected and no description carries its id" and stops
drawing a Mod that was working a second earlier.  Re-running Timbre for every
such event is slow and cannot be done safely while the game runs.

The vault stores the description and metadata of each described Mod under the
launcher cache, keyed by the folder's path with the ``DISABLED_`` prefix
normalised (a toggle keeps the same key).  Files are hardlinked when the
cache is on the same volume, so a deleted Mod leaves the vault's copy intact
and restoring is instant.  Cross-volume caches fall back to copies.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from datetime import datetime, timedelta
from pathlib import Path

from .overtone_mods import (
    MOD_TOML,
    description_file_is_too_new,
    enabled_folder_name,
)

VAULT_DIR = "overtone-vault"
META_NAME = "meta.json"


def _normalized_relative(relative: str) -> str:
    parts = [part for part in relative.replace("\\", "/").split("/") if part]
    if parts:
        parts[-1] = enabled_folder_name(parts[-1])
    return "/".join(parts).lower()


def vault_key(relative: str) -> str:
    digest = hashlib.sha256(_normalized_relative(relative).encode("utf-8"))
    return digest.hexdigest()[:32]


def vault_path(cache_root: Path | str, relative: str) -> Path:
    return Path(cache_root) / VAULT_DIR / vault_key(relative)


def _link_or_copy(source: Path, target: Path, overwrite: bool = False) -> bool:
    if target.exists():
        if not overwrite:
            return False
        try:
            target.unlink()
        except OSError:
            return False
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.link(source, target)
        return True
    except OSError:
        pass
    try:
        shutil.copy2(source, target)
        return True
    except OSError:
        return False


def _merge_tree(source: Path, target: Path) -> int:
    """Link (or copy) files that *target* is missing; returns the count."""
    restored = 0
    for root, dirs, files in os.walk(source):
        relative = Path(root).relative_to(source)
        target_dir = target / relative
        target_dir.mkdir(parents=True, exist_ok=True)
        for name in dirs:
            (target_dir / name).mkdir(exist_ok=True)
        for name in files:
            origin = Path(root) / name
            destination = target_dir / name
            if destination.exists():
                continue
            if _link_or_copy(origin, destination):
                restored += 1
    return restored


def _read_meta(path: Path) -> dict[str, object]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _file_stamp(path: Path) -> list[int] | None:
    try:
        stat = path.stat()
    except OSError:
        return None
    return [stat.st_size, stat.st_mtime_ns]


def _mod_stamp(live_mod: Path) -> dict[str, object]:
    """Inputs a description depends on; a new Mod version changes them."""
    return {
        "mod_ini": _file_stamp(live_mod / "mod.ini"),
        "jasm": _file_stamp(live_mod / ".JASM_ModConfig.json"),
    }


_NON_MOD_INI = {"d3dx.ini", "d3dx_user.ini", "desktop.ini"}


def _content_fingerprint(live_mod: Path) -> str:
    """Hash the Mod's own ini files (names + bytes), not JASM's rewritten ones.

    JASM rewrites ``.JASM_ModConfig.json`` on every install, so its mtime is
    useless for "same version": deleting and re-adding the same archive must
    still restore the vaulted description, while a different version must
    not.  The entry ini files (``mod.ini`` or ``<name>.ini``) carry the mod
    definition and change between versions.
    """
    digest = hashlib.sha256()
    found = False
    try:
        inis = sorted(
            (item for item in live_mod.glob("*.ini") if item.is_file()),
            key=lambda item: item.name.lower(),
        )
    except OSError:
        return ""
    for ini in inis:
        if ini.name.lower() in _NON_MOD_INI:
            continue
        try:
            data = ini.read_bytes()
        except OSError:
            continue
        found = True
        digest.update(ini.name.lower().encode("utf-8", "replace"))
        digest.update(b"\x00")
        digest.update(hashlib.sha256(data).digest())
    return digest.hexdigest() if found else ""


def save_description(
    cache_root: Path | str, live_mod: Path, relative: str
) -> bool:
    """Vault a Mod's ``overtone.mod.toml``/.overtone; True when changed."""
    live_mod = Path(live_mod)
    toml = live_mod / MOD_TOML
    if not toml.is_file():
        return False
    if description_file_is_too_new(toml):
        # A newer build's description is unreadable for this
        # runtime; vaulting it would only let it come back later and block
        # Timbre again.  Leave the vault's previous entry alone.
        return False
    target = vault_path(cache_root, relative)
    target.mkdir(parents=True, exist_ok=True)
    try:
        stat = toml.stat()
    except OSError:
        return False
    meta_path = target / META_NAME
    meta = _read_meta(meta_path)
    current = (
        meta.get("toml_size") == stat.st_size
        and meta.get("toml_mtime_ns") == stat.st_mtime_ns
        and meta.get("relative") == _normalized_relative(relative)
    )
    changed = False
    if not current or not (target / MOD_TOML).is_file():
        if _link_or_copy(toml, target / MOD_TOML, overwrite=True):
            changed = True
    meta_out = {
        "relative": _normalized_relative(relative),
        "saved_at": datetime.now().isoformat(timespec="seconds"),
        "toml_size": stat.st_size,
        "toml_mtime_ns": stat.st_mtime_ns,
        "fingerprint": _content_fingerprint(live_mod),
        **_mod_stamp(live_mod),
    }
    try:
        meta_path.write_text(
            json.dumps(meta_out, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except OSError:
        pass
    live_meta = live_mod / ".overtone"
    if live_meta.is_dir():
        if _merge_tree(live_meta, target / ".overtone"):
            changed = True
    return changed


def has_description(cache_root: Path | str, relative: str) -> bool:
    return (vault_path(cache_root, relative) / MOD_TOML).is_file()


def prune_vault(
    cache_root: Path | str,
    keep_relatives: list[str],
    max_age_days: int = 30,
) -> int:
    """Drop vaulted Mods absent from the library for longer than *max_age_days*.

    Deleting a Mod and re-adding the same archive is common (switch packs,
    clean re-installs).  Pruning immediately threw away the only description
    that could have been restored without Timbre, so entries are kept for a
    grace period; hardlinks make that free on the same volume.
    """
    root = Path(cache_root) / VAULT_DIR
    if not root.is_dir():
        return 0
    keep = {_normalized_relative(relative) for relative in keep_relatives}
    cutoff = datetime.now() - timedelta(days=max(1, int(max_age_days)))
    removed = 0
    for entry in root.iterdir():
        if not entry.is_dir():
            continue
        meta = _read_meta(entry / META_NAME)
        relative = meta.get("relative")
        if isinstance(relative, str) and relative in keep:
            continue
        saved = meta.get("saved_at")
        if not isinstance(saved, str):
            # Unknown age: keep it rather than lose a description.
            continue
        try:
            saved_at = datetime.fromisoformat(saved)
        except ValueError:
            continue
        if saved_at >= cutoff:
            continue
        shutil.rmtree(entry, ignore_errors=True)
        removed += 1
    return removed


def restore_description(
    cache_root: Path | str, live_mod: Path, relative: str
) -> bool:
    """Put a vaulted description back; True when anything was restored.

    The vault remembers the Mod's ``mod.ini``/JASM stamps: a re-extracted
    *different version* under the same folder must be described by Timbre,
    not given the previous version's texture hashes.
    """
    live_mod = Path(live_mod)
    source = vault_path(cache_root, relative)
    toml = source / MOD_TOML
    if not toml.is_file():
        return False
    if description_file_is_too_new(toml):
        # Restoring a newer-format copy would put back exactly the
        # description the pinned runtime refuses; only Timbre's fresh 82 may
        # land.
        return False
    meta = _read_meta(source / META_NAME)
    saved_fingerprint = meta.get("fingerprint")
    if isinstance(saved_fingerprint, str) and saved_fingerprint:
        if _content_fingerprint(live_mod) != saved_fingerprint:
            return False
    else:
        # Older entries predate the content fingerprint: fall back to the
        # file stamps (JASM rewrites .JASM_ModConfig.json, so a re-add may
        # miss until the entry is refreshed).
        current = _mod_stamp(live_mod)
        for key in ("mod_ini", "jasm"):
            saved = meta.get(key)
            now = current.get(key)
            if saved is None and now is None:
                continue
            if saved != now:
                return False
    restored = False
    if not (live_mod / MOD_TOML).is_file():
        restored = _link_or_copy(toml, live_mod / MOD_TOML)
    meta = source / ".overtone"
    if meta.is_dir():
        if _merge_tree(meta, live_mod / ".overtone"):
            restored = True
    return restored
