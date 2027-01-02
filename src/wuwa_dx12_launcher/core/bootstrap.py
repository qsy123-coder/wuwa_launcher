from __future__ import annotations

import json
import os
import shutil
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import startup_log
from .config import AppConfig
from .errors import AppError, ErrorCode
from .ini_manager import IniManager
from .mode_assets import BASELINE_FILES, ModeAssetStore
from .mods import count_mods
from .paths import (
    build_game_paths,
    detect_game_roots,
    detect_xxmi_exe,
    is_xxmi_ready,
    logical_drives,
    missing_xxmi_parts,
    normalize_game_path,
)
from .payload import PayloadManifest, PayloadStore
from .dlss5_runtime import select_runtime
from .portable_paths import PortablePaths
from .xxmi_security import normalize_extra_libraries, sign_config_values


Progress = Callable[[str], None]


@dataclass
class BootstrapResult:
    game: Path
    xxmi: Path
    bundled_xxmi: bool
    mods_count: int
    payload_version: str
    # Shown by the GUI after a prepare: the default (bundled) tree is in use.
    hint: str = ""
    # A WWMI folder that was found but whose XXMI tree is not launchable yet.
    wwmi_found: str = ""

    def to_dict(self) -> dict[str, object]:
        return {
            "game": str(self.game),
            "xxmi": str(self.xxmi),
            "bundled_xxmi": self.bundled_xxmi,
            "mods_count": self.mods_count,
            "payload_version": self.payload_version,
            "hint": self.hint,
            "wwmi_found": self.wwmi_found,
        }


class BootstrapService:
    def __init__(self, portable: PortablePaths, config: AppConfig) -> None:
        self.portable = portable
        self.config = config
        self.payload = PayloadStore(portable.payload)
        self.rejected_xxmi: list[Path] = []

    # ------------------------------------------------------------------ detect
    def detect_game(self) -> Path:
        if self.config.game_root:
            existing = normalize_game_path(self.config.game_root)
            if existing is not None:
                startup_log.log(f"bootstrap: 使用配置的游戏目录 {existing}")
                return existing
            startup_log.log(
                f"bootstrap: 配置的游戏目录当前不可用: {self.config.game_root}",
                "WARNING",
            )
        # A freshly resumed cloud VM can answer the first probe before the
        # mapped game drive is ready.  Retry before declaring E001.
        for attempt in range(1, 4):
            try:
                roots = detect_game_roots()
            except OSError as exc:
                roots = []
                startup_log.log(
                    f"bootstrap: 游戏目录探测失败（第 {attempt} 次）: {exc}", "WARNING"
                )
            if roots:
                startup_log.log(f"bootstrap: 探测到游戏目录 {roots[0].root}")
                return roots[0].root
            startup_log.log(
                f"bootstrap: 第 {attempt} 次未探测到游戏目录（drives={logical_drives()}）",
                "WARNING",
            )
            if attempt < 3:
                time.sleep(1.0)
        raise AppError(
            ErrorCode.GAME_NOT_FOUND,
            "没有找到鸣潮游戏目录",
            hint="请选择 Wuthering Waves Game 目录，或先安装官方启动器",
            context={
                "configured": self.config.game_root,
                "drives": logical_drives(),
            },
        )

    def find_existing_xxmi(self) -> Path | None:
        self.rejected_xxmi = []
        candidates: list[Path] = []
        if self.config.xxmi_exe:
            candidates.append(_xxmi_root_from_exe(Path(self.config.xxmi_exe)))
        detected = detect_xxmi_exe()
        if detected is not None:
            candidates.append(_xxmi_root_from_exe(detected))
        for drive in logical_drives():
            candidates.append(Path(f"{drive}:/XXMI"))
        seen: set[str] = set()
        for root in candidates:
            key = str(root).lower()
            if key in seen:
                continue
            seen.add(key)
            try:
                if not root.is_dir():
                    continue
            except OSError:
                continue
            if is_xxmi_ready(root):
                startup_log.log(f"bootstrap: 复用已安装的 XXMI {root}")
                return root.resolve()
            startup_log.log(
                f"bootstrap: 跳过不完整的 XXMI {root}（需要 WWMI\\d3d11.dll、"
                f"WWMI\\reshade\\d3d12.dll、Resources\\Bin\\XXMI Launcher.exe）",
                "WARNING",
            )
            self.rejected_xxmi.append(root)
        return None

    # ------------------------------------------------------------------ config
    def _load_template(self, xxmi_root: Path) -> dict:
        path = xxmi_root / "XXMI Launcher Config.json"
        if path.is_file():
            try:
                return json.loads(path.read_text(encoding="utf-8-sig"))
            except (OSError, UnicodeDecodeError, json.JSONDecodeError):
                pass
        return {
            "Launcher": {
                "active_importer": "WWMI",
                "enabled_importers": ["WWMI"],
                "auto_update": False,
                "locale": "CN",
                "config_version": "2.4.9",
            },
            "Importers": {"WWMI": {"Importer": {}, "Migoto": {}}},
            "Security": {},
        }

    def _configure_bundled(self, xxmi_root: Path, game: Path) -> None:
        config = self._load_template(xxmi_root)
        launcher = config.setdefault("Launcher", {})
        launcher["active_importer"] = "WWMI"
        launcher["enabled_importers"] = ["WWMI"]
        launcher["auto_update"] = False
        launcher.setdefault("locale", "CN")

        wwmi = xxmi_root / "WWMI"
        importers = config.setdefault("Importers", {})
        wrapper = importers.setdefault("WWMI", {})
        importer = wrapper.setdefault("Importer", {})
        importer["importer_folder"] = str(wwmi)
        importer["game_folder"] = str(game)
        importer["game_exe_names"] = ["Wuthering Waves.exe"]
        importer["process_exe_names"] = ["Client-Win64-Shipping.exe"]
        importer["process_exe_rel_paths"] = ["Client/Binaries/Win64"]
        importer["game_folder_names"] = ["Wuthering Waves Game"]
        importer["game_folder_children"] = ["Client", "Data"]
        importer["use_launch_options"] = False
        importer["game_launch"] = "DIRECT"
        importer["start_method"] = "NATIVE"
        importer["xxmi_dll_inject_mode"] = "DIRECT"
        importer["d3d11_mode_cmd_args"] = "-dx11"
        importer["resource_tier"] = (self.config.resource_tier or "hd").upper()
        importer["launch_count"] = int(importer.get("launch_count", 0) or 0)

        # XXMI injects the importer's main d3d11.dll itself. Listing it again
        # here makes the direct injector fail with "注入额外库 d3d11.dll 失败".
        # Keep any custom libraries the user added to the bundled XXMI; the
        # selected ReShade d3d12.dll goes first.
        raw = importer.get("extra_libraries", "")
        if isinstance(raw, (list, tuple)):
            existing = [str(item).strip() for item in raw if str(item).strip()]
        else:
            existing = [line.strip() for line in str(raw or "").splitlines() if line.strip()]
        keep = [
            line
            for line in existing
            if Path(line).name.lower()
            not in {"d3d11.dll", "d3d12.dll", "wuwaswapchainproxy.dll"}
        ]
        extra = "\n".join([str(wwmi / "reshade" / "d3d12.dll"), *keep])
        sign_config_values(
            config,
            xxmi_root / "Resources" / "Security",
            extra,
        )
        _write_json(xxmi_root / "XXMI Launcher Config.json", config)

    def _configure_existing(self, xxmi_root: Path, game: Path) -> None:
        path = xxmi_root / "XXMI Launcher Config.json"
        if not path.is_file():
            return
        try:
            config = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            return
        importer = (
            config.setdefault("Importers", {})
            .setdefault("WWMI", {})
            .setdefault("Importer", {})
        )
        changed = False
        if not importer.get("game_folder"):
            importer["game_folder"] = str(game)
            changed = True
        if not importer.get("importer_folder"):
            importer["importer_folder"] = str(xxmi_root / "WWMI")
            changed = True
        desired_tier = (self.config.resource_tier or "hd").upper()
        if importer.get("resource_tier") != desired_tier:
            importer["resource_tier"] = desired_tier
            changed = True
        if importer.get("d3d11_mode_cmd_args") != "-dx11":
            importer["d3d11_mode_cmd_args"] = "-dx11"
            changed = True
        if normalize_extra_libraries(config, xxmi_root):
            changed = True
        if changed:
            backup = self.portable.data / "backups" / "xxmi-config-before-launcher.json"
            if not backup.is_file():
                backup.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, backup)
            _write_json(path, config)

    # ------------------------------------------------------------------ mods
    def detect_unready_wwmi(self) -> tuple[Path, list[str]] | None:
        """A WWMI folder that exists but whose XXMI tree cannot launch yet.

        The slow part of the old bootstrap was copying every Mod from such a
        tree into the bundled one (a multi-GB copy before the first launch).
        Keeping the user's folder and asking them to select it in the advanced
        settings reuses their Mods in place and only needs the missing runtime
        files.
        """
        candidates: list[Path] = []
        if self.config.wwmi_dir:
            candidates.append(Path(self.config.wwmi_dir))
        candidates.extend(self.rejected_xxmi)
        try:
            managed_wwmi = (self.portable.xxmi / "WWMI").resolve()
        except OSError:
            managed_wwmi = None
        seen: set[str] = set()
        for candidate in candidates:
            for wwmi in (candidate, candidate / "WWMI"):
                try:
                    key = str(wwmi).lower()
                    if key in seen:
                        continue
                    seen.add(key)
                    if not (wwmi / "d3dx.ini").is_file():
                        continue
                    if not (wwmi / "Core" / "WWMI").is_dir():
                        continue
                    resolved = wwmi.resolve()
                except OSError:
                    continue
                # The bundled tree is the fallback itself; never report it as
                # a user install.  A tree that is already launchable is handled
                # by find_existing_xxmi and needs no hint either.
                if resolved == managed_wwmi:
                    continue
                if is_xxmi_ready(resolved.parent):
                    continue
                return resolved, missing_xxmi_parts(resolved.parent)
        return None

    # --------------------------------------------------------------- payload
    def _verify_payload(
        self,
        only: tuple[str, ...] | None,
        manifest: PayloadManifest,
    ) -> list[str]:
        """Verify what this run will use; report the bad files before raising.

        A payload check used to be silent: E039 reached the user with no file
        names, 一键修复 re-ran the same check and nothing new was learnt.  The
        full list now goes to startup.log and data\\logs\\payload-verify.txt,
        which 导出诊断 carries.
        """
        if self.config.skip_payload_verify_for == manifest.version:
            startup_log.log(
                f"bootstrap: 用户选择跳过便携包校验（payload {manifest.version}）",
                "WARNING",
            )
            return []
        problems = self.payload.verify(only)
        if problems:
            self._report_payload_problems(problems)
        return problems

    def _report_payload_problems(self, problems: list[str]) -> None:
        for line in problems[:200]:
            startup_log.log(f"bootstrap: 便携包校验：{line}", "ERROR")
        if len(problems) > 200:
            startup_log.log(
                f"bootstrap: 便携包校验：另有 {len(problems) - 200} 个文件未列出",
                "ERROR",
            )
        try:
            logs = self.portable.data / "logs"
            logs.mkdir(parents=True, exist_ok=True)
            (logs / "payload-verify.txt").write_text(
                "\n".join(problems) + "\n", encoding="utf-8"
            )
        except OSError as exc:
            startup_log.log(f"bootstrap: 写 payload-verify.txt 失败: {exc}", "WARNING")

    @staticmethod
    def _payload_problem_message(
        problems: list[str],
        manifest: PayloadManifest,
        label: str = "便携包核心校验失败",
    ) -> str:
        head = "；".join(problems[:2])
        extra = f" 等 {len(problems)} 个文件" if len(problems) > 2 else ""
        return f"{label}：{head}{extra}（共 {len(manifest.files)} 个文件）"

    def skip_payload_verify(self) -> str:
        """Accept the current payload despite a failed check (user opt-in).

        Scoped to this manifest version: a re-extracted or updated payload
        gets verified again instead of inheriting the skip.
        """
        try:
            version = self.payload.manifest().version
        except AppError:
            version = ""
        self.config.skip_payload_verify_for = version
        return version

    def _mark_payload(self, manifest: PayloadManifest) -> None:
        try:
            (self.portable.data / "payload.version").write_text(
                manifest.version, encoding="utf-8"
            )
        except OSError as exc:
            startup_log.log(f"bootstrap: 写 payload.version 失败: {exc}", "WARNING")
        if self.config.skip_payload_verify_for:
            self.config.skip_payload_verify_for = ""

    # ------------------------------------------------------------------ run
    def _run_overtone_only(self, progress: Progress | None = None) -> BootstrapResult:
        """First run of a bundle that ships only the DX12 Overtone runtime.

        No XXMI tree, no DX12 add-on, no ReShade: the runtime and Timbre are
        the whole payload.  The library lives in ``data\\XXMI\\WWMI\\Mods`` so
        Overtone and the launcher's mod manager have the usual layout.
        """
        self.portable.ensure()
        self.portable.require_payload()
        manifest = self.payload.manifest()
        marker = self.portable.data / "payload.version"
        first_payload = True
        try:
            first_payload = marker.read_text(encoding="utf-8").strip() != manifest.version
        except OSError:
            pass
        if first_payload:
            if progress:
                progress("正在校验 Overtone 便携包 ...")
            problems = self._verify_payload(None, manifest)
            if problems:
                raise AppError(
                    ErrorCode.ASSET_PREPARE_FAILED,
                    self._payload_problem_message(
                        problems, manifest, "Overtone 便携包校验失败"
                    ),
                    hint="重新解压 Overtone 便携包，或点「跳过校验并继续」",
                    context={"problems": problems[:20]},
                )
            self._mark_payload(manifest)

        if progress:
            progress("正在查找鸣潮 ...")
        game_root = self.detect_game()
        try:
            from .rollback import capture_first_run

            capture_first_run(self.portable.data, build_game_paths(game_root))
        except Exception as exc:  # the snapshot must never block a launch
            startup_log.log(f"bootstrap: 首次快照失败: {exc}", "WARNING")
        mods_dir = self.portable.mods
        mods_dir.mkdir(parents=True, exist_ok=True)
        mods = count_mods(mods_dir)

        self.config.portable = True
        self.config.bootstrapped = True
        self.config.payload_version = manifest.version
        self.config.game_root = str(game_root)
        self.config.wwmi_dir = str(self.portable.xxmi / "WWMI")
        self.config.xxmi_exe = ""
        self.config.mode = "overtone"
        self.config.save(self.portable.data / "config.json")

        if progress:
            progress(f"Overtone 便携包就绪：{mods.count} 个 Mod")
        return BootstrapResult(
            game=game_root,
            xxmi=self.portable.xxmi,
            bundled_xxmi=False,
            mods_count=mods.count,
            payload_version=manifest.version,
        )

    def run(self, progress: Progress | None = None) -> BootstrapResult:
        if self.portable.overtone_only:
            return self._run_overtone_only(progress)
        self.portable.ensure()
        self.portable.require_payload()

        manifest = self.payload.manifest()
        marker = self.portable.data / "payload.version"
        first_payload = True
        try:
            first_payload = marker.read_text(encoding="utf-8").strip() != manifest.version
        except OSError:
            pass

        if progress:
            progress("正在查找鸣潮 ...")
        game_root = self.detect_game()
        game = build_game_paths(game_root)

        existing = None if self.config.use_bundled_xxmi else self.find_existing_xxmi()

        if first_payload:
            # Check only the subtrees this run touches: with a working user
            # install the bundled 580 MB XXMI is never opened, and one
            # unreadable file in it used to block every launch with E039.
            needed = ["dx12", "overtone", "dlss5-nr", "runtimes", "timbre"]
            if existing is None:
                needed.append("XXMI")
            if progress:
                progress("正在校验便携包核心 ...")
            problems = self._verify_payload(tuple(needed), manifest)
            if problems:
                raise AppError(
                    ErrorCode.ASSET_PREPARE_FAILED,
                    self._payload_problem_message(problems, manifest),
                    hint="重新解压完整便携包，或点「跳过校验并继续」",
                    context={"problems": problems[:20], "checked": needed},
                )
            self._mark_payload(manifest)

        hint = ""
        wwmi_found = ""
        if existing is not None:
            xxmi_root = existing
            bundled = False
            if progress:
                progress("使用已安装的 XXMI ...")
        else:
            # Detection only: a WWMI folder that exists but misses part of
            # the runtime is reported to the user instead of triggering the
            # multi-GB Mods copy the old bootstrap did before every start.
            found = self.detect_unready_wwmi()
            if found is not None:
                wwmi, missing = found
                wwmi_found = str(wwmi)
                hint = (
                    f"检测到 WWMI 文件夹 {wwmi}，但这套 XXMI 还缺 "
                    f"{'、'.join(missing) or '运行时文件'}；"
                    "已先用内置 XXMI（默认路径，不含你的 Mod）。"
                    "请在「高级设置」里选择这个 WWMI 文件夹，启动器会自动补全。"
                )
            else:
                hint = (
                    "没有检测到 WWMI 文件夹，已先用内置 XXMI（默认路径，不含你的 Mod）。"
                    "请在「高级设置」里选择你的 WWMI 文件夹。"
                )
            startup_log.log(f"bootstrap: {hint}", "WARNING")
            xxmi_root = self.portable.xxmi
            bundled = True
            if progress:
                progress("正在准备内置 XXMI ...")
            self.payload.ensure_xxmi(
                xxmi_root,
                progress=(lambda message, current, total: progress(message))
                if progress
                else None,
            )

        try:
            from .rollback import capture_first_run

            capture_first_run(
                self.portable.data, game, None if bundled else xxmi_root
            )
        except Exception as exc:  # the snapshot must never block a launch
            startup_log.log(f"bootstrap: 首次快照失败: {exc}", "WARNING")

        if bundled:
            self._configure_bundled(xxmi_root, game_root)
        else:
            self._configure_existing(xxmi_root, game_root)

        if progress:
            progress("正在准备 DX12 资产 ...")
        dx12_dir = self.portable.data / "modes" / "dx12"
        self.payload.stage_dx12_assets(dx12_dir)
        if (dx12_dir / "wwmi_dx12.ini").is_file():
            IniManager.upsert_file(
                dx12_dir / "wwmi_dx12.ini",
                "wwmi-dx12",
                {"wwmi_dir": str(xxmi_root / "WWMI"), "debug": 0},
                force_encoding="utf-16-le",
                force_bom=True,
            )

        store = ModeAssetStore(
            self.portable.data,
            game,
            xxmi_root / "WWMI",
            require_legacy_proxy=False,
        )
        self._seed_legacy_baseline(store)
        store.ensure()

        # Drop a pre-existing standalone ReShade / older DLSS5 install before
        # the first launch, otherwise XXMI and the old files hook each other.
        try:
            from .conflict_cleaner import clean_conflicts

            if progress:
                progress("正在清理旧 ReShade / DLSS5 冲突 ...")
            runtime = select_runtime(self.payload.root)
            report = clean_conflicts(
                game,
                xxmi_root,
                self.payload.root / "XXMI",
                self.portable.data / "backups",
                managed_root=self.portable.data / "modes" / "baseline",
                runtime_source=runtime,
            )
            startup_log.log(
                "bootstrap: 冲突清理完成 "
                f"moved={len(report.moved)} installed={len(report.installed)} "
                f"seeded={report.seeded} backup={report.backup or '-'} "
                f"runtime={runtime.name if runtime else '-'}"
            )
            if report.moved:
                startup_log.log(
                    "bootstrap: 已移走的冲突文件: "
                    + ", ".join(report.moved[:20])
                )
        except Exception as exc:  # cleanup must never block the launch
            startup_log.log(f"bootstrap: 冲突清理失败: {exc}", "WARNING")

        mods = count_mods(xxmi_root / "WWMI" / "Mods")

        self.config.portable = True
        self.config.bootstrapped = True
        self.config.payload_version = manifest.version
        self.config.game_root = str(game_root)
        self.config.wwmi_dir = str(xxmi_root / "WWMI")
        self.config.xxmi_exe = str(xxmi_root / "Resources" / "Bin" / "XXMI Launcher.exe")
        if self.config.mode not in {"dx11", "dx12", "overtone"}:
            self.config.mode = "dx11"
        self.config.save(self.portable.data / "config.json")

        if progress:
            progress(f"准备完成：检测到 {mods.count} 个 Mod")
        return BootstrapResult(
            game=game_root,
            xxmi=xxmi_root,
            bundled_xxmi=bundled,
            mods_count=mods.count,
            payload_version=manifest.version,
            hint=hint,
            wwmi_found=wwmi_found,
        )


    def _seed_legacy_baseline(self, store: ModeAssetStore) -> None:
        """Portable upgrades must not fail when the game is currently on DX12.

        Reuse the old DX11 proxy from a previous launcher baseline or a
        pre-restore backup if one exists. A truly fresh machine has neither,
        and DX11 still works through XXMI without the legacy proxy.
        """
        missing = [
            name
            for name in ("dxgi.dll", "d3d12.dll")
            if not (store.baseline / name).is_file()
        ]
        if not missing:
            return
        candidates = [
            Path.home()
            / "AppData"
            / "Roaming"
            / "WuWaDX12Launcher"
            / "modes"
            / "baseline"
        ]
        candidates.extend(
            sorted(
                self.portable.data.glob("backups/pre-restore-*/Win64"),
                reverse=True,
            )
        )
        for candidate in candidates:
            if not candidate.is_dir():
                continue
            for name in BASELINE_FILES:
                source = candidate / name
                target = store.baseline / name
                if source.is_file() and not target.is_file():
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(source, target)
            if all((store.baseline / name).is_file() for name in missing):
                return


def _xxmi_root_from_exe(exe: Path) -> Path:
    parent = exe.parent
    if parent.name.lower() == "bin" and parent.parent.name.lower() == "resources":
        return parent.parent.parent
    if parent.name.lower() == "bin":
        return parent.parent
    return parent


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(data, indent=4, ensure_ascii=False)
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(text, encoding="utf-8")
    os.replace(temp, path)
