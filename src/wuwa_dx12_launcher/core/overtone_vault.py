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
from pathlib import Path

from .overtone_mods import MOD_TOML, enabled_folder_name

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


def save_description(
    cache_root: Path | str, live_mod: Path, relative: str
) -> bool:
    """Vault a Mod's ``overtone.mod.toml``/.overtone; True when changed."""
    live_mod = Path(live_mod)
    toml = live_mod / MOD_TOML
    if not toml.is_file():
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
        "toml_size": stat.st_size,
        "toml_mtime_ns": stat.st_mtime_ns,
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


def prune_vault(cache_root: Path | str, keep_relatives: list[str]) -> int:
    """Drop vaulted Mods that are no longer in the library."""
    root = Path(cache_root) / VAULT_DIR
    if not root.is_dir():
        return 0
    keep = {_normalized_relative(relative) for relative in keep_relatives}
    removed = 0
    for entry in root.iterdir():
        if not entry.is_dir():
            continue
        relative = _read_meta(entry / META_NAME).get("relative")
        if isinstance(relative, str) and relative in keep:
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
    meta = _read_meta(source / META_NAME)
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
