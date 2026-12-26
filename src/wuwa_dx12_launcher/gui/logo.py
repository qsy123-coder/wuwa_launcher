"""Locate and apply the launcher logo to the Tk window and taskbar."""

from __future__ import annotations

import ctypes
import os
import sys
from pathlib import Path

from .. import APP_ID


def app_icon_path() -> Path | None:
    """Path to ``app.ico`` in a packaged build or the source checkout."""
    candidates: list[Path] = []
    try:
        exe_dir = Path(sys.executable).resolve().parent
        candidates.extend((exe_dir / "assets" / "app.ico", exe_dir / "app.ico"))
    except Exception:
        pass
    try:
        argv0 = Path(sys.argv[0]).resolve()
        candidates.extend((argv0.parent / "assets" / "app.ico", argv0.parent / "app.ico"))
    except Exception:
        pass
    here = Path(__file__).resolve()
    for parent in here.parents:
        candidates.append(parent / "assets" / "app.ico")
        if (parent / "pyproject.toml").is_file():
            break
    seen: set[str] = set()
    for candidate in candidates:
        key = os.path.normcase(str(candidate))
        if key in seen:
            continue
        seen.add(key)
        try:
            if candidate.is_file():
                return candidate
        except OSError:
            continue
    return None


def app_logo_path() -> Path | None:
    ico = app_icon_path()
    if ico is None:
        return None
    png = ico.with_name("logo.png")
    return png if png.is_file() else None


def _set_app_user_model_id() -> None:
    if os.name != "nt":
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
            f"{APP_ID}.App"
        )
    except Exception:
        pass


def apply_window_icon(window) -> None:
    """Give the Tk window/taskbar the launcher logo."""
    _set_app_user_model_id()
    icon = app_icon_path()
    if icon is None:
        return
    text = str(icon)
    try:
        window.iconbitmap(default=text)
    except Exception:
        try:
            window.iconbitmap(text)
        except Exception:
            pass
