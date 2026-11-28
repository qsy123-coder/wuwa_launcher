from __future__ import annotations

import json
import re
import shutil
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Iterable

from .win32 import set_readonly

_IGNORED_NAMES = {"cache", "texture_matches"}


def _safe_name(value: str) -> str:
    return re.sub(r"[^0-9A-Za-z._-]+", "_", value).strip("_") or "item"


def _ignore_cache(directory: str, names: list[str]) -> set[str]:
    return {name for name in names if name.lower() in _IGNORED_NAMES}


@dataclass
class BackupInfo:
    path: Path
    created: str
    tag: str
    entries: list[dict]


class BackupService:
    def __init__(self, root: Path, keep: int = 10) -> None:
        self.root = Path(root)
        self.keep = max(1, int(keep))

    def _next_directory(self, tag: str) -> Path:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        suffix = f"-{_safe_name(tag)}" if tag else ""
        candidate = self.root / f"{stamp}{suffix}"
        counter = 1
        while candidate.exists():
            candidate = self.root / f"{stamp}{suffix}-{counter}"
            counter += 1
        candidate.mkdir(parents=True, exist_ok=False)
        return candidate

    def create(self, paths: Iterable[Path | str], tag: str = "") -> Path | None:
        unique: list[Path] = []
        seen: set[str] = set()
        for item in paths:
            path = Path(item)
            key = str(path.resolve()).lower()
            if key in seen or not path.exists():
                continue
            seen.add(key)
            unique.append(path)
        if not unique:
            return None

        destination = self._next_directory(tag)
        manifest: dict = {
            "created": datetime.now().isoformat(timespec="seconds"),
            "tag": tag,
            "entries": [],
        }
        used_names: set[str] = set()

        for path in unique:
            base = _safe_name(f"{path.parent.name}__{path.name}")
            backup_name = base
            counter = 1
            while backup_name.lower() in used_names:
                backup_name = f"{base}-{counter}"
                counter += 1
            used_names.add(backup_name.lower())
            target = destination / backup_name
            try:
                if path.is_dir():
                    shutil.copytree(path, target, ignore=_ignore_cache)
                    kind = "dir"
                else:
                    shutil.copy2(path, target)
                    kind = "file"
            except OSError:
                continue
            manifest["entries"].append(
                {"source": str(path), "backup": backup_name, "kind": kind}
            )

        if not manifest["entries"]:
            try:
                destination.rmdir()
            except OSError:
                pass
            return None

        (destination / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        self.prune()
        return destination

    def list(self) -> list[BackupInfo]:
        result: list[BackupInfo] = []
        if not self.root.is_dir():
            return result
        for directory in sorted(self.root.iterdir(), key=lambda p: p.name, reverse=True):
            manifest_path = directory / "manifest.json"
            if not manifest_path.is_file():
                continue
            try:
                data = json.loads(manifest_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            result.append(
                BackupInfo(
                    path=directory,
                    created=str(data.get("created", directory.name)),
                    tag=str(data.get("tag", "")),
                    entries=list(data.get("entries", [])),
                )
            )
        return result

    def restore(self, backup_path: Path | str) -> list[str]:
        directory = Path(backup_path)
        manifest_path = directory / "manifest.json"
        if not manifest_path.is_file():
            raise ValueError(f"备份缺少 manifest.json: {directory}")
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
        entries = list(data.get("entries", []))
        self.create([Path(entry["source"]) for entry in entries], tag="before-restore")

        restored: list[str] = []
        for entry in entries:
            source = Path(entry["source"])
            backup = directory / entry["backup"]
            if not backup.exists():
                continue
            source.parent.mkdir(parents=True, exist_ok=True)
            if entry.get("kind") == "dir":
                shutil.copytree(backup, source, dirs_exist_ok=True)
            else:
                set_readonly(source, False)
                shutil.copy2(backup, source)
            restored.append(str(source))
        return restored

    def prune(self) -> None:
        directories = sorted(
            [
                p
                for p in self.root.iterdir()
                if p.is_dir() and (p / "manifest.json").is_file()
            ]
            if self.root.is_dir()
            else [],
            key=lambda p: p.name,
            reverse=True,
        )
        for directory in directories[self.keep :]:
            shutil.rmtree(directory, ignore_errors=True)

    def latest(self) -> BackupInfo | None:
        items = self.list()
        return items[0] if items else None
