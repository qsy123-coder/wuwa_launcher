"""Locate and decode Mod cover/preview images (JASM-compatible rules).

Timbre's ``mod_index`` already exposes a ``cover`` relative path and
``cover_w``/``cover_h`` for most Mods.  As a fallback (and for legacy rows)
detect preview images like JASM does: file names starting with
``.jasm_cover`` (case-insensitive; covers ``.JASM_Cover.*``), ``preview`` or
``cover`` in the root, then one subfolder level.
"""

from __future__ import annotations

import os
from pathlib import Path

IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".jfif", ".webp", ".bmp", ".gif"}
COVER_PRIORITY = (".jasm_cover", "preview", "cover")


def _inside(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except (OSError, ValueError):
        return False


def _is_cover_name(name: str) -> bool:
    low = name.lower()
    return any(low.startswith(prefix) for prefix in COVER_PRIORITY)


def _cover_priority(name: str) -> int:
    low = name.lower()
    for index, prefix in enumerate(COVER_PRIORITY):
        if low.startswith(prefix):
            return index
    return len(COVER_PRIORITY)


def _candidates_in(directory: Path) -> list[Path]:
    try:
        entries = list(directory.iterdir())
    except OSError:
        return []
    images = [
        item
        for item in entries
        if item.is_file()
        and item.suffix.lower() in IMAGE_SUFFIXES
        and _is_cover_name(item.name)
    ]
    images.sort(key=lambda item: (_cover_priority(item.name), item.name.lower()))
    return images


def detect_preview_image(mod_dir: Path | str) -> Path | None:
    """Find the best preview image in *mod_dir* (root, then one level down)."""
    root = Path(mod_dir)
    if not root.is_dir():
        return None
    in_root = _candidates_in(root)
    if in_root:
        return in_root[0]
    try:
        subdirs = sorted(
            (item for item in root.iterdir() if item.is_dir()),
            key=lambda item: item.name.lower(),
        )
    except OSError:
        return None
    for subdir in subdirs:
        found = _candidates_in(subdir)
        if found:
            return found[0]
    return None


def resolve_mod_cover(
    mod: dict[str, object], library_root: Path | str | None = None
) -> Path | None:
    """Resolve a thumbnail source for one Mod row.

    Prefer Timbre's ``cover`` (relative to the Mod folder); reject paths that
    escape the folder.  Fall back to local preview detection.
    """
    raw_path = str(mod.get("path") or "").strip()
    base: Path | None = None
    if raw_path:
        candidate = Path(raw_path)
        if candidate.is_dir():
            base = candidate
    if base is None and library_root:
        relative = str(mod.get("relative") or "").strip()
        if relative:
            candidate = Path(library_root) / relative
            if candidate.is_dir():
                base = candidate
    if base is None:
        return None
    raw_cover = str(mod.get("cover") or "").strip()
    if raw_cover:
        cover = Path(raw_cover)
        if not cover.is_absolute():
            cover = base / cover
        try:
            if (
                cover.is_file()
                and cover.suffix.lower() in IMAGE_SUFFIXES
                and _inside(cover, base)
            ):
                return cover
        except OSError:
            pass
    return detect_preview_image(base)


def cover_cache_key(path: Path | str | None) -> tuple[str, int, int] | None:
    if path is None:
        return None
    target = Path(path)
    try:
        stat = target.stat()
    except OSError:
        return None
    return (os.path.normcase(str(target.resolve())), int(stat.st_mtime_ns), int(stat.st_size))


def attach_cover_metadata(
    mods: list[dict[str, object]], library_root: Path | str | None = None
) -> None:
    """Resolve covers in a worker and store cache metadata on each Mod dict."""
    for mod in mods:
        if not isinstance(mod, dict):
            continue
        try:
            path = resolve_mod_cover(mod, library_root)
            key = cover_cache_key(path)
        except Exception:
            path = None
            key = None
        mod["_thumb_path"] = str(path) if path is not None else ""
        mod["_thumb_key"] = "|".join(str(part) for part in key) if key else ""
        mod["_thumb_ready"] = True


def load_thumbnail(path: Path | str, width: int, height: int):
    """Decode *path* and crop/fit it to ``width x height`` (Pillow Image).

    Must be called off the Tk main thread; the returned Pillow Image contains
    no Tk objects and may be turned into ImageTk.PhotoImage on the main thread.
    """
    from PIL import Image, ImageOps

    target = Path(path)
    resample = getattr(Image, "Resampling", Image).LANCZOS
    with Image.open(target) as image:
        try:
            image.draft("RGB", (max(1, width * 2), max(1, height * 2)))
        except Exception:
            pass
        try:
            image.seek(0)
        except Exception:
            pass
        if image.mode in ("RGBA", "LA") or (
            image.mode == "P" and "transparency" in image.info
        ):
            rgba = image.convert("RGBA")
            background = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
            foreground = Image.alpha_composite(background, rgba).convert("RGB")
        else:
            foreground = image.convert("RGB")
        return ImageOps.fit(
            foreground,
            (max(1, int(width)), max(1, int(height))),
            method=resample,
            centering=(0.5, 0.5),
        )
