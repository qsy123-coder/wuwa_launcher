"""Semantic wrappers over Timbre's native IPC (Phase 1, native shell).

All methods forward to Timbre 26.1223.0's own Rust backend through
:class:`~wuwa_dx12_launcher.core.timbre_client.TimbreClient`.  The launcher no
longer reimplements deployment, tier choice, launch arguments, Mod intake or
profile writes.
"""

from __future__ import annotations

import re
import threading
import tomllib
from pathlib import Path
from typing import Any, Iterable

from .timbre_client import TimbreClient, TimbreCommandError, TimbreError, TimbreUnavailable

TIERS = ("uhd", "hd", "sd")
GAME_ID = "wuwa"


class TimbreService:
    """UI-facing semantic API backed by native Timbre commands."""

    def __init__(self, client: TimbreClient) -> None:
        self.client = client
        self._prepare_lock = threading.Lock()
        self._pending_migrations: dict[Path, tuple[bytes, bytes, int, int]] = {}

    # ------------------------------------------------------------------ setup
    def provision(
        self, library: Path | str | None = None, install: Path | str | None = None
    ) -> dict[str, object]:
        """Seed baseline config/files before the first native call.

        When the game folder in Timbre's config changes, stop a hidden
        backend that may already be running so the next invoke reads the
        updated config instead of reusing the stale in-memory install path.
        """
        report = self.client.seed_baseline()
        self.client.ensure_config()
        changed = False
        if library is not None or install is not None:
            changed = bool(
                self.client.ensure_game_provision(library, install)
            )
        if changed or (isinstance(report, dict) and report.get("kept") == "repaired"):
            self.client.stand_down()
        report = dict(report) if isinstance(report, dict) else {}
        report["game_config_changed"] = changed
        return report

    def set_library(self, library: Path | str) -> None:
        """Point Timbre's game config at *library* and restart the hidden backend."""
        self.client.set_game_library(library)
        self.client.stand_down()

    def self_test(self) -> dict[str, object]:
        """Call a few read-only commands to verify the native contract."""
        checks: dict[str, object] = {}
        for command, args in (
            ("runtime_standing", None),
            ("runtime_launcher", None),
            ("runtime_settings", None),
            ("mod_index", None),
        ):
            try:
                value = self.client.invoke(command, args, timeout=15.0)
                checks[command] = {"ok": True, "value": value}
            except TimbreError as exc:
                checks[command] = {"ok": False, "error": str(exc)}
        return checks

    def game_config(self) -> dict[str, Any]:
        """Timbre's per-game config (mods_root, game_folder, ...)."""
        import json

        path = self.client.game_config_path
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    # ---------------------------------------------------------------- runtime
    def standing(self) -> dict[str, Any]:
        return self.client.invoke("runtime_standing") or {}

    def runtime_launcher(self) -> dict[str, Any]:
        return self.client.invoke("runtime_launcher") or {}

    def update_runtime_launcher(self, **changes: Any) -> dict[str, Any]:
        """Patch runtime launcher settings with Timbre's full ``said`` struct.

        Timbre expects the complete struct (``start_client_directly``,
        ``launch_arguments``, ``keys_held``); read the current value, apply
        *changes* and write it back.
        """
        current = self.runtime_launcher()
        said = {
            "start_client_directly": bool(
                current.get("start_client_directly", False)
            ),
            "launch_arguments": str(current.get("launch_arguments") or ""),
            "keys_held": int(current.get("keys_held") or 0),
        }
        for key, value in changes.items():
            if key in said:
                said[key] = value
        result = self.client.invoke("set_runtime_launcher", {"said": said})
        return result if isinstance(result, dict) else said

    def runtime_settings(self) -> dict[str, Any]:
        return self.client.invoke("runtime_settings") or {}

    def runtime_diagnostics(self) -> dict[str, Any]:
        return self.client.invoke("runtime_diagnostics") or {}

    def runtime_wanted(self) -> dict[str, Any]:
        return self.client.invoke("runtime_wanted") or {}

    def deploy(self) -> list[dict[str, Any]]:
        """Deploy Overtone's runtime files into the game's Win64 folder."""
        return self.client.invoke("deploy_runtime", timeout=240.0) or []

    def remove_runtime(self) -> Any:
        return self.client.invoke("remove_runtime")

    def clean_runtime_files(self) -> Any:
        return self.client.invoke("clean_runtime_files")

    # ----------------------------------------------------------- tiers/launch
    def play_tiers(self) -> dict[str, Any] | None:
        """First-call tier probe; Timbre returns null after keep_play_tier."""
        return self.client.invoke("play_tiers")

    def set_tier(self, tier: str) -> None:
        value = (tier or "").lower().strip()
        if value not in TIERS:
            raise ValueError(f"unknown tier: {tier!r}")
        self.client.invoke("keep_play_tier", {"tier": value})

    def play(self) -> Any:
        """Native deploy + launch of the game's Kuro wrapper."""
        return self.client.invoke("play_game", timeout=180.0)

    def open_game_launcher(self) -> Any:
        return self.client.invoke("open_game_launcher")

    def last_session(self) -> dict[str, Any] | None:
        return self.client.invoke("last_session")

    # ----------------------------------------------------------------- mods
    def describe_library(self) -> dict[str, Any]:
        return self.client.invoke("describe_library", timeout=240.0) or {}

    def rescan(self) -> dict[str, Any]:
        try:
            return self.client.invoke("rescan", timeout=120.0) or {}
        except TimbreUnavailable as exc:
            if not any(code in str(exc) for code in ("10053", "10054", "连接断开")):
                raise
            self.client.stand_down()
        except TimbreCommandError as exc:
            if "readonly database" not in str(exc).lower():
                raise
            self.client.stand_down()
            # Repair only the native index's Windows read-only flag.
            import os
            import stat

            index = self.client.game_config_path.with_name("index.sqlite")
            if os.name == "nt" and index.is_file() and not index.is_symlink():
                try:
                    if index.stat().st_file_attributes & stat.FILE_ATTRIBUTE_READONLY:
                        index.chmod(stat.S_IWRITE)
                except OSError as error:
                    raise TimbreError(f"模组索引只读，请检查写入权限：{index}") from error
        # Never replay play_game, imports or other mutating commands.
        return self.client.invoke("rescan", timeout=120.0) or {}

    @staticmethod
    def _header(path: Path) -> bytes:
        try:
            with path.open("rb") as stream:
                return stream.read(4096).removeprefix(b"\xef\xbb\xbf")
        except OSError:
            return b""

    def _migration_candidates(self) -> dict[Path, tuple[bytes, bytes, int, int]]:
        """Use the native index and its schema marker, never rewrite Mod files."""
        root = (self.game_config() or {}).get("mods_root")
        if not root:
            return {}
        root = Path(root).resolve()
        try:
            schema = tomllib.loads(
                (root / ".overtone/library.toml").read_text("utf-8-sig")
            )
        except (OSError, ValueError):
            schema = {}
        pending = {}
        for row in self.mod_index():
            if not row.get("path"):
                continue
            folder = Path(row["path"]).resolve()
            if not folder.is_relative_to(root):
                continue
            desc = self._header(folder / "overtone.mod.toml")
            fmt = re.search(rb"(?m)^\s*format\s*=\s*(\d+)", desc)
            if not fmt:
                continue
            export = self._header(folder / ".overtone/export.toml")
            rev = re.search(rb"(?m)^\s*export\s*=\s*(\d+)", export)
            version = int(fmt[1])
            target = schema.get("description", 98)
            expected = schema.get("export", 0)
            if not isinstance(target, int) or not isinstance(expected, int):
                continue
            if (target and version > target) or (rev and expected and int(rev[1]) > expected):
                continue
            if (version < target or (rev and int(rev[1]) < expected)
                    or not re.search(rb"""(?m)^\s*id\s*=\s*["'][^"']+["']""", desc)):
                pending[folder] = (desc, export, target, expected)
        return pending

    def prepare_library(self, *, describe: bool = False) -> tuple[dict, dict, list[Path]]:
        """Only cold intake migrates old exports. Re-read native IDs afterwards."""
        with self._prepare_lock:
            scan = self.rescan()
            pending = self._migration_candidates()
            migrated = []
            if any(self._pending_migrations.get(p) != v for p, v in pending.items()):
                self.client.stand_down()
                scan = self.rescan()
                remaining = self._migration_candidates()
                migrated = [p for p in pending if p not in remaining
                            and (p / "overtone.mod.toml").is_file()]
                pending = remaining
            self._pending_migrations = pending
            report = self.describe_library() if describe else {}
            if describe:
                scan = self.rescan()
            return scan, report, migrated

    def library(self) -> list[dict[str, Any]]:
        return self.client.invoke("library") or []

    def mod_index(self) -> list[dict[str, Any]]:
        return self.client.invoke("mod_index") or []

    def loadout(self) -> dict[str, Any]:
        return self.client.invoke("loadout") or {}

    def presets(self) -> list[dict[str, Any]]:
        return self.client.invoke("presets") or []

    def set_mod_states(self, ids: Iterable[int], enabled: bool) -> dict[str, Any]:
        return (
            self.client.invoke(
                "set_mod_states",
                {"ids": [int(item) for item in ids], "enabled": bool(enabled)},
                timeout=120.0,
            )
            or {}
        )

    def delete_mods(self, ids: Iterable[int]) -> Any:
        """Delete Mods through Timbre (moves their folders to the Recycle Bin)."""
        return self.client.invoke(
            "delete_mods",
            {"ids": [int(item) for item in ids]},
            timeout=120.0,
        )

    def mod_pane(self, mod_id: int, names: list[str]) -> Any:
        return self.client.invoke(
            "mod_pane", {"id": int(mod_id), "names": [str(n) for n in names]}
        )

    def mod_switches(self, mod_id: int, names: list[str]) -> Any:
        return self.client.invoke(
            "mod_switches", {"id": int(mod_id), "names": [str(n) for n in names]}
        )

    def rederive_mod(self, mod_id: int) -> Any:
        return self.client.invoke("rederive_mod", {"id": int(mod_id)})

    def update_anyway(self, folders: Iterable[str]) -> Any:
        return self.client.invoke(
            "update_anyway", {"folders": [str(f) for f in folders]}
        )

    def recover_mod_pictures(self, mod_id: int) -> Any:
        return self.client.invoke("recover_mod_pictures", {"id": int(mod_id)})

    # ---------------------------------------------------------------- updates
    def check_updates(self, *, asked: bool = False) -> dict[str, Any]:
        """Ask Timbre to compare itself and the runtime with upstream releases.

        The launcher preflights connectivity before calling this, so the IPC
        deadline is kept short to avoid holding Timbre's IPC lock for minutes.
        """
        return (
            self.client.invoke(
                "look_at_releases", {"asked": bool(asked)}, timeout=25.0
            )
            or {}
        )

    def release_list(self, since: Iterable[object] | None = None) -> dict[str, Any]:
        return (
            self.client.invoke(
                "release_list", {"since": list(since) if since else []}, timeout=90.0
            )
            or {}
        )

    def release_notes(self, ids: Iterable[str]) -> list[dict[str, Any]]:
        return (
            self.client.invoke(
                "release_notes", {"ids": [str(item) for item in ids]}, timeout=90.0
            )
            or []
        )

    def install_update(self) -> Any:
        """Install the newer Timbre update through Timbre's own updater."""
        return self.client.invoke("install_update", timeout=600.0)

    def fetch_runtime_payload(self) -> dict[str, Any]:
        return (
            self.client.invoke("fetch_runtime_payload", timeout=180.0) or {}
        )

    # ---------------------------------------------------------------- helpers
    @staticmethod
    def deploy_lines(steps: Any) -> list[str]:
        """Human-readable lines from ``deploy_runtime``'s step array."""
        lines: list[str] = []
        if not isinstance(steps, list):
            return lines
        for step in steps:
            if not isinstance(step, dict):
                continue
            label = str(step.get("label") or "")
            did = str(step.get("did") or "")
            if label:
                lines.append(f"{label} ({did})" if did else label)
        return lines

    @staticmethod
    def available_update(check: dict[str, Any] | None) -> Any:
        """The update descriptor from ``look_at_releases``, or ``None``."""
        if not isinstance(check, dict):
            return None
        update = check.get("update")
        return update if update else None
