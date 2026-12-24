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


def count_mod_roots(mods_dir: Path | str) -> ModsSummary:
    """Count real Mod roots (matching what Overtone/Timbre list).

    ``count_mods`` counts every folder holding any ``*.ini``; a single Mod
    with sub-folders (``Sword/mod.ini``, ``ButtonUI/*.ini``) is counted more
    than once, while a native GLB Mod without any ini is not counted at all.
    ``iter_mod_roots`` stops at each Mod root (JASM config / description /
    top-level ini), which matches Timbre's ``mod_index`` count.
    """
    root = Path(mods_dir)
    if not root.is_dir():
        return ModsSummary(path=root, count=0, names=[])
    try:
        from .overtone_mods import iter_mod_roots

        found = iter_mod_roots(root)
    except Exception:
        found = []
    if found:
        names = sorted((path.name for path in found), key=str.lower)
        return ModsSummary(path=root, count=len(names), names=names[:200])
    return count_mods(root)
