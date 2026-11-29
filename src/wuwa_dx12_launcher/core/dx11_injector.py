from __future__ import annotations

import hashlib
import json
import re
import shutil
import sys
import time
from pathlib import Path
from typing import Callable

import psutil

from . import startup_log
from .coexist import apply_low_latency_hooks, start_delay_guard
from .config import AppConfig
from .dlss5_config import clamp_performance
from .errors import AppError, ErrorCode
from .launcher import GAME_PROCESS, shell_execute_runas, split_extra_args
from .migoto_log import ensure_logging, logging_enabled
from .models import GamePaths
from .nvidia_smooth_motion import CONFLICT_HINT as SMOOTH_MOTION_HINT
from .nvidia_smooth_motion import probe_smooth_motion
from .process_guard import ProcessGuard
from .reshade_filters import ReshadeFilters
from .win32 import get_process_module_paths, is_admin
from .xxmi_security import sign_config_values


def _same_file(left: Path, right: Path) -> bool:
    """Cheap identity check for the swap-chain proxy DLL."""
    try:
        left_stat = left.stat()
        right_stat = right.stat()
    except OSError:
        return False
    if left_stat.st_size != right_stat.st_size:
        return False
    if left_stat.st_mtime_ns == right_stat.st_mtime_ns:
        return True
    try:
        return hashlib.sha256(left.read_bytes()).digest() == hashlib.sha256(
            right.read_bytes()
        ).digest()
    except OSError:
        return False


def build_dx11_args(tier: str, extra_args: str = "") -> list[str]:
    tokens = split_extra_args(extra_args)
    filtered = [
        token
        for token in tokens
        if not re.match(
            r"^-(?:dx11|dx12|d3d11|d3d12|krqlv)(?:=|$)", token, re.IGNORECASE
        )
    ]
    return [f"-krqlv={tier.lower().strip()}", "-dx11", *filtered]


class Dx11Launcher:
    """Launch DX11 through the user's own XXMI installation.

    XXMI already owns the working injection chain (3dmloader + extra
    libraries + signed config).  The launcher only asks XXMI to start the
    active WWMI importer without its window:

        XXMI Launcher.exe -x WWMI -n

    This preserves the exact DX11 configuration the user runs manually,
    including the ReShade/RenoDX extra libraries, instead of racing XXMI
    with a second LoadLibrary of the same d3d11.dll.
    """

    def __init__(
        self,
        config: AppConfig,
        game: GamePaths,
        wwmi_dir: Path,
        process_guard: ProcessGuard,
        xxmi_exe: Path | None = None,
        require_admin: bool = True,
        require_frame_modules: bool = False,
        shell_execute: Callable[[Path | str, list[str], Path | str], int] = shell_execute_runas,
    ) -> None:
        self.config = config
        self.game = game
        self.wwmi_dir = Path(wwmi_dir)
        self.process_guard = process_guard
        self.xxmi_exe = Path(xxmi_exe) if xxmi_exe else None
        self.require_admin = require_admin
        self.require_frame_modules = require_frame_modules
        self.shell_execute = shell_execute
        self.main_dll = self.wwmi_dir / "d3d11.dll"
        self.reshade_dll = self.wwmi_dir / "reshade" / "d3d12.dll"
        self.reshade_dir = self.wwmi_dir / "reshade"
        self.reshade_log = self.reshade_dir / "ReShade.log"
        self.migoto_log = self.wwmi_dir / "d3d11_log.txt"
        self.xxmi_config = self.wwmi_dir.parent / "XXMI Launcher Config.json"
        self._sm_fallback_used = False

    # ------------------------------------------------------------------ config
    def _install_swapchain_proxy(self) -> Path | None:
        """Deploy WuWaSwapchainProxy.dll next to 3DMigoto when coexisting.

        Smooth Motion makes the game present through IDXGISwapChain3, which
        3DMigoto hands out unwrapped.  The proxy wraps the swap chain again so
        Present reaches HackerSwapChain and the mods load.
        """
        if not getattr(self.config, "coexist", False):
            return None
        target = self.wwmi_dir / "WuWaSwapchainProxy.dll"

        candidates: list[Path] = []
        configured = str(getattr(self.config, "swapchain_proxy", "") or "")
        if configured:
            candidates.append(Path(configured))
        try:
            launcher_dir = Path(sys.argv[0]).resolve().parent
        except (OSError, IndexError):
            launcher_dir = Path.cwd()
        candidates.extend(
            [
                launcher_dir / "WuWaSwapchainProxy.dll",
                launcher_dir / "payload" / "XXMI" / "WWMI" / "WuWaSwapchainProxy.dll",
                Path(__file__).resolve().parents[3]
                / "tools"
                / "swapchain_proxy"
                / "WuWaSwapchainProxy.dll",
            ]
        )
        source = next((item for item in candidates if item.is_file()), None)
        if source is None:
            if target.is_file():
                return target
            startup_log.log(
                "DX11: 已开启插帧共存但找不到 WuWaSwapchainProxy.dll；"
                "游戏用 IDXGISwapChain3 时会绕过 3DMigoto，Mod 不会加载",
                "WARNING",
            )
            return None

        # Replace an older proxy: the first 0.2.27 build imported
        # libwinpthread-1.dll and XXMI's injector rejected it.
        if target.is_file() and _same_file(target, source):
            return target
        try:
            shutil.copy2(source, target)
            startup_log.log(f"DX11: 已安装交换链代理 {target}（来自 {source}）")
            return target
        except OSError as exc:
            startup_log.log(
                f"DX11: 安装交换链代理失败 {source} -> {target}: {exc}", "WARNING"
            )
            return target if target.is_file() else None

    def _sync_xxmi_config(self, tier: str) -> None:
        if not self.xxmi_config.is_file():
            raise AppError(
                ErrorCode.XXMI_SIGN_FAILED,
                "找不到 XXMI Launcher Config.json",
                hint="确认 WWMI 目录位于 XXMI 安装目录下",
                context={"path": str(self.xxmi_config)},
            )
        try:
            data = json.loads(self.xxmi_config.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise AppError(
                ErrorCode.XXMI_SIGN_FAILED,
                "读取 XXMI 配置失败",
                hint="先用 XXMI Launcher 正常启动一次",
                detail=str(exc),
            ) from exc
        backup = self.xxmi_config.with_name(
            "XXMI Launcher Config.before-launcher.json"
        )
        if not backup.is_file():
            try:
                shutil.copy2(self.xxmi_config, backup)
            except OSError:
                pass
        importer = (
            data.get("Importers", {}).get("WWMI", {}).get("Importer", {})
            if isinstance(data, dict)
            else {}
        )
        if not isinstance(importer, dict):
            importer = {}
        importer["resource_tier"] = tier.upper()
        importer["d3d11_mode_cmd_args"] = "-dx11"
        importer["game_launch"] = "DIRECT"
        # A manually selected XXMI often keeps a stale game_folder from another
        # drive, and an empty extra_libraries list.  XXMI then starts the wrong
        # copy or never injects ReShade's d3d12.dll, which surfaces as E032
        # ("game process did not load WWMI/ReShade modules").
        importer["importer_folder"] = str(self.wwmi_dir)
        importer["game_folder"] = str(self.game.root)
        importer["game_exe_names"] = ["Wuthering Waves.exe"]
        importer["process_exe_names"] = ["Client-Win64-Shipping.exe"]
        importer["process_exe_rel_paths"] = ["Client/Binaries/Win64"]
        importer["game_folder_names"] = ["Wuthering Waves Game"]
        importer["game_folder_children"] = ["Client", "Data"]
        # XXMI rewrites d3dx.ini from this override tree on every launch
        # (overwrite_ini=True).  A log_level we set in the file alone is lost
        # within a second, so the switch has to live here as well.
        d3dx_ini = importer.get("d3dx_ini")
        if isinstance(d3dx_ini, dict):
            d3dx_ini["logging"] = {"Logging": {"log_level": "info"}}
        # Belt and braces: with overwrite_ini the launcher's own edit is lost
        # within a second; the file is already complete, so stop XXMI from
        # regenerating it.
        importer["overwrite_ini"] = False
        importer["start_method"] = "NATIVE"
        importer["xxmi_dll_inject_mode"] = "DIRECT"
        data.setdefault("Importers", {}).setdefault("WWMI", {})["Importer"] = importer
        migoto = importer.get("deployed_migoto_signatures")
        # Order matters: the proxy must load before ReShade so ReShade hooks
        # on top of it (game -> ReShade -> proxy -> 3DMigoto).  With the proxy
        # outermost, ReShade's Present never reaches HackerSwapChain.
        #
        # Preserve the user's own XXMI "extra libraries" entries.  Rebuilding
        # this list from just the proxy and ReShade used to erase every custom
        # injection library on each DX11 launch.  The importer's own d3d11.dll
        # is the one line XXMI's direct injector rejects; drop only that.
        raw = importer.get("extra_libraries", "")
        if isinstance(raw, (list, tuple)):
            existing = [str(item).strip() for item in raw if str(item).strip()]
        else:
            existing = [line.strip() for line in str(raw or "").splitlines() if line.strip()]
        proxy = self._install_swapchain_proxy()
        keep: list[str] = []
        for line in existing:
            try:
                resolved = Path(line).resolve()
            except OSError:
                resolved = Path(line)
            name = resolved.name.lower()
            # The importer's main DLL is injected by XXMI itself; any copy in
            # extra_libraries (including one from an older XXMI tree) makes
            # Direct Mode fail.
            if name == "d3d11.dll":
                continue
            # ReShade and the swap-chain proxy are launcher-managed; drop every
            # old copy (another drive/XXMI tree) and re-add the selected ones
            # below in the required order.
            if name == "d3d12.dll" and resolved.parent.name.lower() == "reshade":
                continue
            if name == "wuwaswapchainproxy.dll":
                continue
            keep.append(line)
        libraries: list[str] = []
        if proxy is not None:
            libraries.append(str(proxy))
        libraries.append(str(self.reshade_dll))
        libraries.extend(keep)
        try:
            sign_config_values(
                data,
                self.wwmi_dir.parent / "Resources" / "Security",
                "\n".join(libraries),
            )
        except OSError as exc:
            startup_log.log(f"DX11: 写入 XXMI 签名失败: {exc}", "WARNING")
        else:
            # The importer's own d3d11/d3dcompiler signatures are unrelated to
            # extra_libraries; keep them so XXMI does not redeploy the importer.
            if isinstance(migoto, dict) and migoto:
                importer["deployed_migoto_signatures"] = migoto
        payload = json.dumps(data, ensure_ascii=False, indent=2)
        self.xxmi_config.write_text(payload + "\n", encoding="utf-8")

    # ------------------------------------------------------------------ waits
    def _wait_for_pid(self, timeout: float) -> int:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            for process in psutil.process_iter(["pid", "name"]):
                try:
                    if (process.info.get("name") or "").lower() == GAME_PROCESS:
                        return int(process.info["pid"])
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    continue
            time.sleep(1.0)
        raise AppError(
            ErrorCode.GAME_START_TIMEOUT,
            "DX11 游戏进程未出现",
            hint="确认 XXMI 能以 -n 模式启动；检查 XXMI 日志",
        )

    @staticmethod
    def _has_module(modules: list[str], path: Path) -> bool:
        needle = str(path).lower()
        return any(needle in item.lower() for item in modules)

    def _wait_for_modules(
        self, pid: int, expected: list[Path], timeout: float = 30.0
    ) -> list[str]:
        expected_lower = [str(path).lower() for path in expected]
        deadline = time.monotonic() + timeout
        latest: list[str] = []
        while time.monotonic() < deadline:
            latest = get_process_module_paths(pid)
            lowered = [item.lower() for item in latest]
            if all(any(want in item for item in lowered) for want in expected_lower):
                return latest
            time.sleep(0.5)
        return latest

    def _read_new_log(self, offset: int) -> str:
        if not self.reshade_log.is_file():
            return ""
        try:
            size = self.reshade_log.stat().st_size
            start = offset if size >= offset else 0
            with self.reshade_log.open("rb") as handle:
                handle.seek(start)
                return handle.read().decode("utf-8", errors="ignore")
        except OSError:
            return ""

    def _coexist_delay_ms(self) -> int:
        try:
            value = int(getattr(self.config, "coexist_delay_ms", 150) or 150)
        except (TypeError, ValueError):
            value = 150
        return max(50, min(5000, value))

    def _probe_smooth_motion_settled(
        self, pid: int, migoto_started: bool, timeout: float = 5.0
    ):
        """Probe after the first presented frame, not right after injection.

        Smooth Motion registers ``InvisibleWindowClassNvPresent`` when its
        proxy presents for the first time.  The old check ran before that
        moment and reported "not active" on machines that were being taken
        over.  When 3DMigoto already wrote a log we have a positive signal and
        return at once; otherwise allow the window a few seconds to appear.
        """
        status = probe_smooth_motion(
            pid, modules=None, reshade_dir=self.reshade_dir
        )
        if status.active or migoto_started:
            return status
        deadline = time.monotonic() + timeout
        while not status.active and time.monotonic() < deadline:
            time.sleep(0.5)
            status = probe_smooth_motion(
                pid, modules=None, reshade_dir=self.reshade_dir
            )
        return status

    def _migoto_wrote_since(self, mark: tuple[int, int] | None) -> bool:
        """True when 3DMigoto wrote anything since *mark*.

        A size comparison alone misses the normal case: 3DMigoto recreates
        ``d3d11_log.txt`` at startup, so the new file is smaller than the old
        one until it grows past it.  The mtime half catches that.
        """
        try:
            stat = self.migoto_log.stat()
        except OSError:
            return False
        if stat.st_size <= 0:
            return False
        return (stat.st_size, stat.st_mtime_ns) != mark

    def _wait_for_migoto(
        self,
        pid: int,
        mark: tuple[int, int] | None,
        timeout: float = 30.0,
    ) -> bool:
        """Wait for 3DMigoto's first flushed log line.

        On a slow tree the DLL can be injected, hook the swap chain and still
        have an empty (buffered) log for many seconds; the old "no new bytes
        = not initialised" check killed the game before it finished loading.
        """
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self._migoto_wrote_since(mark):
                return True
            if not psutil.pid_exists(pid):
                return False
            time.sleep(0.5)
        return False

    def _smooth_motion_error(
        self, smooth_motion, quirks: int, migoto_started: bool, log_on: bool
    ) -> AppError:
        hint = (
            "NVIDIA App → 图形 → 鸣潮：关闭『AI 插帧/Smooth Motion』后重开；"
            "要保留插帧，在设置里勾选『插帧共存』"
            f"（3DMigoto 初始化延迟 {self._coexist_delay_ms()}ms，越小越早接管交换链）"
        )
        if getattr(self.config, "coexist", False):
            hint += (
                "；已开启共存仍被抢先：驱动比 3DMigoto 更早，"
                "只能关闭插帧或改用 ASI 链（调大延迟只会更晚，不解决问题）"
            )
        detail = smooth_motion.detail
        if not log_on:
            detail += "；3DMigoto 日志被关闭（log_level=disabled），无法用日志确认 hook"
        return AppError(
            ErrorCode.SMOOTH_MOTION_SWAPCHAIN,
            "英伟达 App 的插帧抢走了交换链，Mod 无法加载",
            hint=hint,
            detail=detail,
            context={
                "quirks": quirks,
                "migoto_started": migoto_started,
                "coexist": bool(getattr(self.config, "coexist", False)),
            },
        )

    def _swapchain_stolen(self, offset: int, threshold: int = 100) -> int:
        """Count 3DMigoto's ``Hooking Quirk`` re-entries since *offset*.

        When the driver's frame generator owns the swap chain, every
        ``CreateSwapChainForHwnd`` call re-enters 3DMigoto's hook, which logs
        ``Unexpected call back ... passing through`` and never attaches.  A
        handful of lines is normal; hundreds per second means the game's swap
        chain is gone.
        """
        if not self.migoto_log.is_file():
            return 0
        try:
            size = self.migoto_log.stat().st_size
            start = offset if size >= offset else 0
            with self.migoto_log.open("rb") as handle:
                handle.seek(start)
                tail = handle.read().decode("utf-8", errors="ignore")
        except OSError:
            return 0
        return tail.count("Hooking Quirk: Unexpected call back")

    def _wait_for_renodx(self, offset: int, timeout: float = 45.0) -> str:
        deadline = time.monotonic() + timeout
        text = ""
        while time.monotonic() < deadline:
            text = self._read_new_log(offset)
            lowered = text.lower()
            if "failed to load add-on" in lowered and "renodx" in lowered:
                raise AppError(
                    ErrorCode.RESHADE_ADDON_FAILED,
                    "RenoDX DLSS add-on 加载失败",
                    hint="检查 ReShade/RenoDX 版本；第 1114 错误通常表示 add-on 初始化失败",
                    detail=text[-2000:],
                )
            if "renodx dlss" in lowered or (
                "renodx" in lowered and "registered add-on" in lowered
            ):
                return text
            time.sleep(0.5)
        raise AppError(
            ErrorCode.RESHADE_ADDON_FAILED,
            "RenoDX DLSS add-on 未在日志中出现",
            hint=f"确认 {self.reshade_dir} 下有 RenoDX add-on，且 ReShade 版本匹配",
            detail=text[-2000:],
        )

    # ------------------------------------------------------------------ launch
    def launch(
        self,
        tier: str,
        extra_args: str = "",
        on_status: Callable[[str], None] | None = None,
        timeout: float = 180.0,
    ) -> dict[str, object]:
        try:
            return self._launch_once(tier, extra_args, on_status, timeout)
        except AppError as exc:
            detail = str(exc.detail or "")
            if exc.code != ErrorCode.RESHADE_ADDON_FAILED or "1114" not in detail:
                raise
            if on_status:
                on_status("RenoDX 首次加载返回 1114，结束进程后重试一次 ...")
            try:
                self.process_guard.stop()
            except AppError:
                pass
            time.sleep(3.0)
            return self._launch_once(tier, extra_args, on_status, timeout)

    def _launch_once(
        self,
        tier: str,
        extra_args: str = "",
        on_status: Callable[[str], None] | None = None,
        timeout: float = 180.0,
    ) -> dict[str, object]:
        if self.require_admin and not is_admin():
            raise AppError(
                ErrorCode.ADMIN_REQUIRED,
                "DX11 启动需要管理员权限",
                hint="以管理员身份运行启动器，或使用预提升的测试 runner",
            )
        if self.xxmi_exe is None or not self.xxmi_exe.is_file():
            raise AppError(
                ErrorCode.XXMI_NOT_FOUND,
                "未找到 XXMI Launcher.exe",
                hint="在设置中指定 XXMI Launcher.exe，或重新安装 XXMI",
                context={"path": str(self.xxmi_exe) if self.xxmi_exe else ""},
            )
        exe_parent = self.xxmi_exe.parent
        if exe_parent.name.lower() == "bin" and exe_parent.parent.name.lower() == "resources":
            exe_root = exe_parent.parent.parent
            try:
                mismatched = exe_root.resolve() != self.wwmi_dir.parent.resolve()
            except OSError:
                mismatched = False
            if mismatched:
                raise AppError(
                    ErrorCode.XXMI_NOT_FOUND,
                    "XXMI Launcher.exe 与 WWMI 目录不是同一套 XXMI",
                    hint=f"点“一键修复”统一为内置 XXMI（{self.wwmi_dir.parent}）",
                    context={
                        "xxmi_exe": str(self.xxmi_exe),
                        "wwmi_dir": str(self.wwmi_dir),
                    },
                )
        for path in (self.main_dll, self.reshade_dll):
            if not path.is_file():
                raise AppError(
                    ErrorCode.MODE_ASSET_MISSING,
                    f"DX11 注入文件缺失：{path}",
                    hint=(
                        f"检查 {self.wwmi_dir} 与 {self.reshade_dir}；"
                        "可点“一键修复”改用内置 XXMI"
                    ),
                )

        # Without the add-on ReShade starts and the game runs, but no DLSS5
        # add-on ever registers; waiting 60 s only to raise E033 hides the
        # actual cause.  Fail fast with the file that is missing.
        addon = self.reshade_dir / "renodx-dlss5.addon64"
        if self.reshade_dir.is_dir() and not addon.is_file():
            raise AppError(
                ErrorCode.RESHADE_ADDON_FAILED,
                "缺少 RenoDX DLSS add-on",
                hint=(
                    f"点“一键修复”重新安装 {addon}；"
                    "或把 payload\\XXMI\\WWMI\\reshade\\renodx-dlss5.addon64 复制过去"
                ),
                context={"path": str(addon)},
            )

        clamped = clamp_performance(self.reshade_dir / "ReShade.ini")
        if clamped:
            startup_log.log(
                "DX11: 已限制 DLSS5 性能参数（防止 watchdog 丢帧）: "
                + "; ".join(clamped)
            )

        filters = ReshadeFilters(self.config, self.game, self.wwmi_dir)
        applied = filters.apply_for_launch("dx11")
        if applied.get("applied"):
            if on_status:
                on_status(
                    "ReShade 滤镜："
                    + (Path(str(applied["preset"])).stem if applied.get("preset") else "沿用当前预设")
                )
            startup_log.log(f"DX11: ReShade 滤镜 -> {applied}")

        original_log_size = self.reshade_log.stat().st_size if self.reshade_log.is_file() else 0
        # Without logging there is no d3d11_log.txt, and "no log" is
        # indistinguishable from "3DMigoto never initialised".
        ensure_logging(self.wwmi_dir / "d3dx.ini")
        migoto_offset = 0
        migoto_mark: tuple[int, int] | None = None
        try:
            stat = self.migoto_log.stat()
        except OSError:
            pass
        else:
            migoto_offset = stat.st_size
            migoto_mark = (stat.st_size, stat.st_mtime_ns)
        if on_status:
            on_status("同步 XXMI 画质档位 ...")
        coexist = None
        if getattr(self.config, "coexist", True):
            # Must run before XXMI reads the config, otherwise a 500 ms delay
            # lets the driver's frame generator create the swap chain first.
            delay = self._coexist_delay_ms()
            coexist = apply_low_latency_hooks(self.wwmi_dir, delay_ms=delay)
            # XXMI regenerates d3dx.ini from its own template about a second
            # into its launch and puts 500 ms / log_level=disabled back.  A
            # single write here is lost; keep it pinned until the game has
            # read the file.
            start_delay_guard(self.wwmi_dir, delay_ms=delay)
        self._sync_xxmi_config(tier)

        if on_status:
            on_status("正在通过 XXMI 启动 DX11（UAC）...")
        result = self.shell_execute(
            self.xxmi_exe,
            ["-x", "WWMI", "-n"],
            self.xxmi_exe.parent,
        )
        if result <= 32:
            raise AppError(
                ErrorCode.ELEVATION_REQUIRED,
                "XXMI 启动被 UAC/权限拦截",
                hint="以管理员身份运行启动器/测试 runner",
                detail=f"ShellExecuteW={result}",
            )

        if on_status:
            on_status("等待 Client-Win64-Shipping.exe ...")
        pid = self._wait_for_pid(timeout)

        if on_status:
            on_status("检查 WWMI/ReShade 模块 ...")
        modules = self._wait_for_modules(
            pid, [self.main_dll, self.reshade_dll], timeout=40.0
        )
        lowered = [item.lower() for item in modules]
        missing = [
            str(path)
            for path in (self.main_dll, self.reshade_dll)
            if not any(str(path).lower() in item for item in lowered)
        ]
        if missing:
            conflict_text = self._read_new_log(original_log_size)
            if "another reshade instance" in conflict_text.lower():
                dxgi = self.game.win64 / "dxgi.dll"
                raise AppError(
                    ErrorCode.RESHADE_CONFLICT,
                    "DX11 注入被残留的 DX12 ReShade dxgi.dll 阻止",
                    hint=f"删除 {dxgi} 后重试，或点“一键修复”自动清理",
                    detail=conflict_text[-2000:],
                    context={"conflict": str(dxgi), "missing": missing},
                )
            raise AppError(
                ErrorCode.INJECTION_FAILED,
                "游戏进程未加载 WWMI/ReShade 模块",
                hint="检查 XXMI 的 Extra Libraries 是否启用且签名有效",
                context={"missing": missing, "modules": modules[-40:]},
            )

        frame_modules = [
            item
            for item in modules
            if Path(item).name.lower() in {"nvngx_dlssg.dll", "sl.dlss_g.dll"}
        ]
        if self.require_frame_modules and len(frame_modules) < 2:
            raise AppError(
                ErrorCode.RESHADE_ADDON_FAILED,
                "未检测到 DLSS-G 模块",
                hint="确认 RenoDX DLSS/插帧已在游戏内初始化",
                context={"modules": modules},
            )

        if on_status:
            on_status("等待 RenoDX DLSS add-on 日志 ...")
        log_text = self._wait_for_renodx(original_log_size, timeout=60.0)

        # 3DMigoto's log is the only positive proof that it owns the swap
        # chain; read it before probing because a started 3DMigoto means the
        # driver proxy window has already lost and there is nothing to wait
        # for.
        migoto_started = self._migoto_wrote_since(migoto_mark)
        log_on = logging_enabled(self.wwmi_dir / "d3dx.ini")

        # Smooth Motion keeps the injection chain "healthy" while stealing the
        # swap chain: modules load, the add-on registers, yet no frame ever
        # reaches 3DMigoto, so the user sees no green text and no mods.  The
        # proxy window appears with the first presented frame, i.e. after the
        # old probe had already run; probe now and give it a few seconds when
        # 3DMigoto produced no log of its own.
        smooth_motion = self._probe_smooth_motion_settled(pid, migoto_started)
        if smooth_motion.active and not migoto_started:
            # The driver proxy is present; 3DMigoto may still be in its init
            # delay or simply have a buffered log.  Give it a real window
            # before declaring the swap chain stolen.
            if on_status:
                on_status("插帧已进入进程，等待 3DMigoto 初始化（最多 30 秒）...")
            migoto_started = self._wait_for_migoto(
                pid, migoto_mark, timeout=30.0
            )
        if smooth_motion.active:
            startup_log.log(
                "DX11: 检测到英伟达 App AI 插帧（Smooth Motion）已进入游戏进程: "
                + smooth_motion.detail
                + (
                    "；3DMigoto 已初始化"
                    if migoto_started
                    else "；3DMigoto 日志被关闭，未产生初始化证据"
                    if not log_on
                    else "；3DMigoto 没有初始化"
                ),
                "WARNING",
            )
            if migoto_started:
                quirks = self._swapchain_stolen(migoto_offset)
                if quirks > 100:
                    raise self._smooth_motion_error(smooth_motion, quirks, True, log_on)
                if on_status:
                    on_status("共存检查通过：插帧已进入游戏，Mod 正常加载")
            elif log_on:
                # Logging was on and 3DMigoto wrote nothing: it really never
                # took the swap chain.  The proxy window is the positive
                # signal that used to be missing (log_level=disabled made the
                # old "quirks > 100" check unreachable).
                raise self._smooth_motion_error(smooth_motion, 0, False, True)
            else:
                # No log means no evidence either way.  A machine where the
                # mods do load can also run with 3DMigoto's log disabled, so
                # do not turn this into a hard error; say what is unknown and
                # what to do if the green text is missing.
                if on_status:
                    on_status(
                        "插帧在游戏进程内，但 3DMigoto 日志被关闭，无法确认 Mod 是否加载；"
                        "看不到绿字就开启『插帧共存』或关闭插帧"
                    )

        # A loaded d3d11.dll is not proof that 3DMigoto initialised: with a
        # missing/unreadable d3dx.ini the module maps and never hooks, so there
        # is no log line, no overlay and no mods.  Report that instead of
        # calling the launch healthy.
        if not smooth_motion.active and not migoto_started:
            if not log_on:
                startup_log.log(
                    "DX11: XXMI 重写了 d3dx.ini（log_level=disabled），无法判断 3DMigoto 是否注入",
                    "WARNING",
                )
            else:
                startup_log.log(
                    "DX11: 3DMigoto 没有初始化（d3d11_log.txt 无新增），Mod 与绿字都不会出现",
                    "WARNING",
                )
                if on_status:
                    on_status("3DMigoto 未初始化：Mod/绿字不会出现，导出诊断可看 wwmi.txt")

        # The game can create a window, load both DLLs and exit a few seconds
        # later (3DMigoto under a broken/non-ASCII XXMI tree does exactly
        # this).  A pid_exists() sample races the DLL unload: the PID stays
        # valid while ReShade tears down its hooks, so the launcher used to
        # report “已启动” for a process that had already quit and the E021 →
        # bundled-XXMI/runtime fallback never ran.  Wait on the process object
        # instead of sampling it.
        exited = False
        exit_code: int | None = None
        try:
            process: psutil.Process | None = psutil.Process(pid)
        except psutil.NoSuchProcess:
            process = None
            exited = True
        if process is not None:
            try:
                exit_code = process.wait(timeout=8.0)
                exited = True
            except psutil.TimeoutExpired:
                pass  # still alive after 8 seconds: a normal launch
            except psutil.NoSuchProcess:
                exited = True
            except psutil.AccessDenied:
                pass  # cannot observe it; do not turn that into a failure
        if exited:
            tail = self._read_new_log(original_log_size)
            raise AppError(
                ErrorCode.GAME_START_TIMEOUT,
                "游戏启动后立即退出",
                hint=(
                    "如果不是内置 data\\XXMI，请点“一键修复”改用内置 XXMI；"
                    "否则检查游戏崩溃日志或反作弊提示"
                ),
                detail=tail[-2000:],
                context={
                    "pid": pid,
                    "xxmi": str(self.wwmi_dir.parent),
                    "exit_code": exit_code,
                },
            )

        return {
            "mode": "dx11",
            "pid": pid,
            "modules": modules,
            "frame_modules": frame_modules,
            "smooth_motion": smooth_motion.as_dict(),
            "smooth_motion_hint": SMOOTH_MOTION_HINT if smooth_motion.active else "",
            "coexist": coexist.changed if coexist else [],
            "reshade_log": str(self.reshade_log),
            "log_tail": log_text[-2000:],
        }
