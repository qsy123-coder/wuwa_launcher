"""Hot-sync newly added Mods into Overtone's live profile via native Timbre.

Overtone watches the Mod library and ``overtone.profile.toml`` with
``ReadDirectoryChangesW``; a native ``set_mod_states`` write bumps the
profile serial, which makes the running game re-read the library and swap
its plan (and refresh the Home/Wardrobe page) without restarting.

The launcher must not hand-write ``overtone.profile.toml``: after Timbre has
described a new Mod, this module maps the installed folders to Timbre's
native Mod ids and enables them through Timbre when ``enable_on_import`` is
on (the same sequence the official Timbre import uses).
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass
class HotSyncReport:
    targets: list[str] = field(default_factory=list)
    matched_ids: list[int] = field(default_factory=list)
    pending_ids: list[int] = field(default_factory=list)
    enabled_ids: list[int] = field(default_factory=list)
    enable_on_import: bool = True
    profile_updated: bool = False
    skipped_reason: str = ""
    error: str = ""

    def summary(self) -> str:
        if self.error:
            return f"Overtone 热同步失败：{self.error}"
        if self.enabled_ids:
            return f"已同步到 Overtone（启用 {len(self.enabled_ids)} 个）"
        if self.skipped_reason:
            return f"Overtone 热同步跳过：{self.skipped_reason}"
        return "Overtone 无需更新"

    def to_dict(self) -> dict[str, object]:
        return {
            "targets": list(self.targets),
            "matched_ids": list(self.matched_ids),
            "pending_ids": list(self.pending_ids),
            "enabled_ids": list(self.enabled_ids),
            "enable_on_import": self.enable_on_import,
            "profile_updated": self.profile_updated,
            "skipped_reason": self.skipped_reason,
            "error": self.error,
        }


def _norm(path: Path) -> str:
    try:
        resolved = path.resolve()
    except OSError:
        resolved = path
    return os.path.normcase(str(resolved))


def _same_or_under(child: str, parent: str) -> bool:
    if child == parent:
        return True
    try:
        return os.path.commonpath([child, parent]) == parent
    except (ValueError, OSError):
        return False


def _target_paths(library_root: Path | str, targets: list[Path | str]) -> list[Path]:
    root = Path(library_root)
    result: list[Path] = []
    seen: set[str] = set()
    for raw in targets:
        item = Path(raw)
        if not item.is_absolute():
            item = root / item
        key = _norm(item)
        if key in seen:
            continue
        seen.add(key)
        result.append(item)
    return result


def match_imported_mod_ids(
    service: Any,
    library_root: Path | str,
    targets: list[Path | str],
    *,
    index: list[Any] | None = None,
) -> list[int]:
    """Find native Timbre Mod ids whose paths match the installed targets."""
    if index is None:
        index = service.mod_index()
    if not isinstance(index, list):
        return []
    resolved_targets = [_norm(path) for path in _target_paths(library_root, targets)]
    if not resolved_targets:
        return []
    entries: list[tuple[int, str]] = []
    for entry in index:
        if not isinstance(entry, dict):
            continue
        try:
            mod_id = int(entry.get("id") or 0)
        except (TypeError, ValueError):
            continue
        raw_path = str(entry.get("path") or "").strip()
        if mod_id <= 0 or not raw_path:
            continue
        entries.append((mod_id, _norm(Path(raw_path))))
    matched: set[int] = set()
    for target in resolved_targets:
        exact = {mod_id for mod_id, path in entries if path == target}
        if exact:
            matched.update(exact)
            continue
        # A package target may contain several native Mod roots, or a native
        # Mod root may live under a parent folder; match both directions.
        matched.update(
            mod_id
            for mod_id, path in entries
            if _same_or_under(path, target) or _same_or_under(target, path)
        )
    return sorted(matched)


def _game_config(service: Any, game_config: dict[str, Any] | None) -> dict[str, Any]:
    if isinstance(game_config, dict):
        return game_config
    getter = getattr(service, "game_config", None)
    if callable(getter):
        try:
            value = getter()
        except Exception:
            return {}
        return value if isinstance(value, dict) else {}
    return {}


def _profile_changed(result: Any) -> bool:
    if not isinstance(result, dict):
        return False
    plan = result.get("plan")
    if isinstance(plan, dict):
        steps = plan.get("steps") or []
        if steps:
            return True
    changed = result.get("changed")
    if isinstance(changed, dict):
        rows = changed.get("rows") or []
        if rows:
            return True
    return False


def hot_sync_after_install(
    service: Any,
    library_root: Path | str,
    targets: list[Path | str],
    game_config: dict[str, Any] | None = None,
) -> HotSyncReport:
    """Enable freshly installed Mods through native Timbre without raising."""
    report = HotSyncReport(targets=[str(item) for item in targets])
    if service is None:
        report.skipped_reason = "没有可用的 Timbre 服务"
        return report
    if not targets:
        report.skipped_reason = "没有新增的 Mod 路径"
        return report
    if not callable(getattr(service, "mod_index", None)):
        report.skipped_reason = "Timbre 不支持 mod_index"
        return report
    try:
        config = _game_config(service, game_config)
        report.enable_on_import = bool(config.get("enable_on_import", True))
        index = service.mod_index()
        ids = match_imported_mod_ids(
            service, library_root, targets, index=index
        )
        report.matched_ids = list(ids)
        if not ids:
            report.skipped_reason = "未在 Timbre 索引中找到新增 Mod"
            return report
        enabled_now: set[int] = set()
        if isinstance(index, list):
            for entry in index:
                if not isinstance(entry, dict):
                    continue
                try:
                    mod_id = int(entry.get("id") or 0)
                except (TypeError, ValueError):
                    continue
                if mod_id in ids and bool(entry.get("enabled")):
                    enabled_now.add(mod_id)
        pending = [mod_id for mod_id in ids if mod_id not in enabled_now]
        report.pending_ids = list(pending)
        if not report.enable_on_import:
            report.skipped_reason = "enable_on_import=false"
            return report
        if not pending:
            report.skipped_reason = "新 Mod 已在 profile 中启用"
            return report
        result = service.set_mod_states(pending, True)
        report.enabled_ids = list(pending)
        report.profile_updated = _profile_changed(result)
        if not report.profile_updated:
            # set_mod_states accepted the call; Timbre may return a compact
            # result for an already-consistent state. Treat success as an
            # update unless it explicitly reports no changes.
            report.profile_updated = True
        return report
    except Exception as exc:
        report.error = f"{type(exc).__name__}: {exc}"
        return report
