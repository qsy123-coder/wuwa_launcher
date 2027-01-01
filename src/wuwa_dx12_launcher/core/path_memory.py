"""Per-user path hints shared by separately extracted launcher packages."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

from .config import AppConfig, AppPaths
from .paths import (
    detect_game_roots, detect_wwmi_dirs, detect_xxmi_exe,
    expected_xxmi_exe, normalize_game_path, validate_wwmi_dir,
)


def _read(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _directory(value: object) -> Path | None:
    if not isinstance(value, str) or not value or "\x00" in value:
        return None
    path = Path(value)
    try:
        return path if path.is_absolute() and path.is_dir() else None
    except OSError:
        return None


def restore_paths(config: AppConfig) -> None:
    base = AppPaths().base
    saved = _read(base / "paths.json")
    native = _read(base.parent / "com.timbre.app/games/wuwa/config.json")
    for candidate in (config.game_root, saved.get("game_root"), native.get("game_folder")):
        folder = _directory(candidate)
        game = normalize_game_path(folder) if folder else None
        if game:
            if str(game) != config.game_root:
                config.bootstrapped = False
            config.game_root = str(game)
            break
    else:
        config.bootstrapped = False
    current = _directory(config.wwmi_dir)
    if not current or not validate_wwmi_dir(current):
        current = None
        if config.xxmi_exe and "\x00" not in config.xxmi_exe and Path(config.xxmi_exe).is_file():
            sibling = Path(config.xxmi_exe).parent.parent.parent / "WWMI"
            if validate_wwmi_dir(sibling):
                current = sibling
        if current is None:
            current = _directory(saved.get("wwmi_dir"))
        loader = native.get("loader")
        if (not current or not validate_wwmi_dir(current)) and isinstance(loader, dict):
            current = _directory(loader.get("asked"))
        if current and validate_wwmi_dir(current):
            config.wwmi_dir = str(current)
            config.use_bundled_xxmi = False
            config.bootstrapped = False
    if current and validate_wwmi_dir(current):
        exe = expected_xxmi_exe(current)
        if exe.is_file() and str(exe) != config.xxmi_exe:
            config.xxmi_exe = str(exe)
            config.bootstrapped = False
    if not _directory(config.overtone_library):
        library = _directory(saved.get("overtone_library"))
        if library:
            config.overtone_library = str(library)


def suggest_paths(game_text: str, wwmi_text: str, exe_text: str) -> tuple[str, str, str]:
    """Probe only missing/invalid fields. Leave ambiguous installations for selection."""
    game = normalize_game_path(game_text)
    if not game:
        roots = detect_game_roots()
        if len(roots) == 1:
            game = roots[0].root
    wwmi = _directory(wwmi_text)
    if not wwmi or not validate_wwmi_dir(wwmi):
        wwmi = None
        exe = Path(exe_text) if exe_text and Path(exe_text).is_file() else detect_xxmi_exe()
        if exe:
            sibling = exe.parent.parent.parent / "WWMI"
            if validate_wwmi_dir(sibling):
                wwmi = sibling
        if not wwmi:
            candidates = detect_wwmi_dirs(game)
            if len(candidates) == 1:
                wwmi = candidates[0].path
    if wwmi:
        exe = expected_xxmi_exe(wwmi)
        if exe.is_file():
            exe_text = str(exe)
    return str(game or game_text), str(wwmi or wwmi_text), exe_text


def remember_paths(config: AppConfig) -> None:
    path = AppPaths().base / "paths.json"
    try:
        saved = _read(path)
        data = {}
        for key in ("game_root", "wwmi_dir", "overtone_library"):
            value = getattr(config, key)
            folder = _directory(value)
            if key == "game_root" and folder:
                folder = normalize_game_path(folder)
            if key == "wwmi_dir" and folder:
                if config.use_bundled_xxmi or not validate_wwmi_dir(folder):
                    folder = None
            if folder:
                data[key] = str(folder)
            elif value and isinstance(saved.get(key), str):
                data[key] = saved[key]
        if data == saved:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
            tmp = Path(handle.name)
        try:
            tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)
    except (OSError, ValueError):
        # A read-only profile must not break portable operation.
        return
