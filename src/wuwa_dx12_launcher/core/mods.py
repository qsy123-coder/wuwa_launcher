from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass
class ModsSummary:
    path: Path
    count: int
    names: list[str]

    def to_dict(self) -> dict[str, object]:
        return {"path": str(self.path), "count": self.count, "names": self.names}


def count_mods(mods_dir: Path | str) -> ModsSummary:
    root = Path(mods_dir)
    if not root.is_dir():
        return ModsSummary(path=root, count=0, names=[])

    owners: dict[str, str] = {}
    try:
        for ini in root.rglob("*.ini"):
            if not ini.is_file():
                continue
            name = ini.name.lower()
            if name not in {"mod.ini", "d3dx.ini", "d3dx_user.ini"} and not name.endswith(".ini"):
                continue
            parent = ini.parent
            if parent == root:
                continue
            try:
                relative = parent.relative_to(root).as_posix()
            except ValueError:
                continue
            owners.setdefault(relative, parent.name)
    except OSError:
        pass

    names = [owners[key] for key in sorted(owners.keys(), key=str.lower)]
    return ModsSummary(path=root, count=len(names), names=names[:200])
