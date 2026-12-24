from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import APP_MUTEX, APP_NAME, __version__
from .app import Application
from .core import startup_log
from .core.diagnostics import log_error
from .core.errors import AppError, ErrorCode
from .core.paths import check_environment


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="wuwa-dx12-launcher",
        description=f"{APP_NAME} v{__version__}",
    )
    parser.add_argument("--gui", action="store_true", help="启动图形界面（默认）")
    parser.add_argument("--check", action="store_true", help="检测环境并输出 JSON")
    parser.add_argument("--deploy", action="store_true", help="部署/修复 WWMI-DX12 add-on")
    parser.add_argument("--launch", action="store_true", help="启动当前模式")
    parser.add_argument(
        "--switch",
        choices=["dx11", "dx12", "overtone"],
        help="切换模式并启动（overtone = Timbre 的 DX12 启动方式）",
    )
    parser.add_argument(
        "--overtone-payload",
        type=Path,
        help="Overtone payload 目录（默认 %%APPDATA%%\\Overtone\\payload）",
    )
    parser.add_argument(
        "--overtone-direct",
        action="store_true",
        help="Overtone 模式直接启动 Client-Win64-Shipping.exe（默认走 Wuthering Waves.exe）",
    )
    parser.add_argument(
        "--overtone-library",
        type=Path,
        help="覆盖 Overtone Mod 库目录（含 overtone.profile.toml 的目录）",
    )
    parser.add_argument(
        "--overtone-official",
        action="store_true",
        help=(
            "跟随官方 Overtone/Timbre：payload 取自 %%APPDATA%%\\Overtone\\payload，"
            "不校验哈希、不改写描述/库标记；需要设置 timbre_exe 指向官方 Timbre"
        ),
    )
    parser.add_argument(
        "--no-mod-sync",
        action="store_true",
        help="启动 Overtone 时不按文件夹 DISABLED_ 前缀自动同步 profile",
    )
    parser.add_argument(
        "--mods",
        action="store_true",
        help="列出 Mod 以及 Overtone profile 的激活状态（JSON）",
    )
    parser.add_argument(
        "--mods-sync",
        action="store_true",
        help="按文件夹 DISABLED_ 前缀同步 Overtone 的 [drawn] 列表",
    )
    parser.add_argument(
        "--mod-enable",
        action="append",
        metavar="MOD",
        help="启用 Mod：去掉 DISABLED_ 前缀并写入 profile（可重复）",
    )
    parser.add_argument(
        "--mod-disable",
        action="append",
        metavar="MOD",
        help="停用 Mod：加 DISABLED_ 前缀并移出 profile（可重复）",
    )
    parser.add_argument(
        "--mods-import",
        action="store_true",
        help="启动/重启 Timbre，把新装 Mod 导入 Overtone 库并等待 intake 完成",
    )
    parser.add_argument(
        "--timbre-exe",
        type=Path,
        help="Timbre 可执行文件路径（默认自动查找 F:\\Timbre\\timbre.exe 等）",
    )
    parser.add_argument(
        "--restart-timbre",
        action="store_true",
        help="Timbre 已在运行时先关闭再重启（它只在启动时做 intake）",
    )
    parser.add_argument(
        "--reshade",
        action="store_true",
        help="启动时启用 ReShade 滤镜（shader 搜索路径 + 预设）",
    )
    parser.add_argument(
        "--no-reshade",
        action="store_true",
        help="启动时不改动 ReShade 滤镜配置",
    )
    parser.add_argument(
        "--preset",
        help="ReShade 预设：.ini 绝对路径或预设名（在 ReShade 目录/presets 里查找）",
    )
    parser.add_argument(
        "--reshade-shaders",
        help="额外的 ReShade Shaders 目录（多个用 ; 分隔）",
    )
    parser.add_argument(
        "--reshade-presets",
        help="额外的预设目录（多个用 ; 分隔）",
    )
    parser.add_argument(
        "--no-reshade-chain",
        action="store_true",
        help="Overtone 模式不链式加载 ReShade（默认链式）",
    )
    parser.add_argument(
        "--no-reshade-light",
        action="store_true",
        help="Overtone 链式时仍使用所选预设（含 MXAO/深度效果，可能掉帧和残影）",
    )
    parser.add_argument(
        "--filters",
        action="store_true",
        help="输出 ReShade 滤镜状态与可用预设",
    )
    parser.add_argument("--no-launch", action="store_true", help="仅切换文件，不启动游戏")
    parser.add_argument("--prepare", action="store_true", help="冻结 DX11 基线并准备 DX12 资产")
    parser.add_argument("--bootstrap", action="store_true", help="便携版首次准备")
    parser.add_argument("--portable-check", action="store_true", help="输便携路径/核心/Mod 状态")
    parser.add_argument("--diagnose", action="store_true", help="打包诊断信息")
    parser.add_argument("--logs", action="store_true", help="输出日志文件位置（不启动）")
    parser.add_argument("--advanced", action="store_true", help="打开高级界面")
    parser.add_argument("--no-admin", action="store_true", help="标准用户模式（不要求管理员）")
    parser.add_argument("--status", action="store_true", help="输出双模式状态")
    parser.add_argument("--restore-baseline", action="store_true", help="恢复当前可用的 DX11 基线")
    parser.add_argument(
        "--rollback",
        action="store_true",
        help="一键回退到第一次打开启动器前的文件状态",
    )
    # Hidden bridge entry: spawned by OvertoneLauncher, never shown in help.
    parser.add_argument("--overtone-bridge", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--bridge-library", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--bridge-game-pid", type=int, default=0, help=argparse.SUPPRESS)
    parser.add_argument("--bridge-game-root", help=argparse.SUPPRESS)
    parser.add_argument("--bridge-state", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--bridge-cache", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--bridge-timbre", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--bridge-interval-ms", type=int, default=400, help=argparse.SUPPRESS)
    parser.add_argument("--bridge-intake-timeout", type=float, default=180.0, help=argparse.SUPPRESS)
    parser.add_argument("--bridge-idle-hours", type=float, default=12.0, help=argparse.SUPPRESS)
    parser.add_argument("--no-bridge-intake", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--bridge-official", action="store_true", help=argparse.SUPPRESS)
    # Hidden worker entry: the elevated bridge starts this with explorer's
    # medium token so Timbre's WebView2 can create its browser process.
    parser.add_argument("--timbre-worker", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--timbre-host", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--tier", choices=["uhd", "hd", "sd"], help="画质档位")
    parser.add_argument(
        "--follow-game-tier",
        dest="follow_game_tier",
        action="store_true",
        default=None,
        help="实验：Overtone 不传 -krqlv，跟随游戏档位（会卡在启动前，默认关）",
    )
    parser.add_argument(
        "--no-follow-game-tier",
        dest="follow_game_tier",
        action="store_false",
        help="Overtone 写 -krqlv=<档位>（默认行为）",
    )
    parser.add_argument(
        "--no-tier-fallback",
        dest="tier_fallback",
        action="store_false",
        default=None,
        help="关闭启动后「资源图集缺失崩溃 → 自动换档重试」",
    )
    parser.add_argument("--zip", type=Path, help="使用本地 wwmi-dx12 zip")
    parser.add_argument("--game-root", type=Path, help="覆盖游戏根目录")
    parser.add_argument("--wwmi-dir", type=Path, help="覆盖 WWMI 目录")
    parser.add_argument("--xxmi", type=Path, help="覆盖 XXMI Launcher.exe")
    parser.add_argument("--debug", action="store_true", help="输出调试日志")
    parser.add_argument(
        "--coexist",
        action="store_true",
        help="DX11 插帧共存：把 3DMigoto 初始化提前到 --coexist-delay 毫秒",
    )
    parser.add_argument(
        "--coexist-delay",
        type=int,
        help="插帧共存的 3DMigoto 初始化延迟（毫秒，默认 150，允许 50-5000）",
    )
    return parser


def _apply_overrides(app: Application, args: argparse.Namespace) -> None:
    if args.game_root:
        app.config.game_root = str(args.game_root)
    if args.wwmi_dir:
        app.config.wwmi_dir = str(args.wwmi_dir)
    if args.xxmi:
        app.config.xxmi_exe = str(args.xxmi)
    if args.tier:
        # 命令行显式给了档位就照做，不跟随游戏，自动检测也不再覆盖。
        app.config.resource_tier = args.tier
        app.config.resource_tier_user_set = True
        app.config.overtone_follow_game_tier = False
    if getattr(args, "follow_game_tier", None) is not None:
        app.config.overtone_follow_game_tier = bool(args.follow_game_tier)
    if getattr(args, "tier_fallback", None) is not None:
        app.config.overtone_tier_fallback = bool(args.tier_fallback)
    if args.debug:
        app.config.debug_log = True
    if args.advanced:
        app.config.advanced_ui = True
    if args.no_admin:
        app.dual_mode.require_admin = False
    if getattr(args, "coexist", False):
        app.config.coexist = True
    if getattr(args, "coexist_delay", None) is not None:
        app.config.coexist_delay_ms = max(50, min(5000, int(args.coexist_delay)))
    if getattr(args, "overtone_payload", None):
        app.config.overtone_payload = str(args.overtone_payload)
    if getattr(args, "overtone_direct", False):
        app.config.overtone_start_client_directly = True
    if getattr(args, "overtone_library", None):
        app.config.overtone_library = str(args.overtone_library)
    if getattr(args, "overtone_official", False):
        from .core.overtone_mods import set_official_mode

        app.config.overtone_official = True
        set_official_mode(True)
    if getattr(args, "no_mod_sync", False):
        app.config.overtone_sync_mods = False
    if getattr(args, "timbre_exe", None):
        app.config.timbre_exe = str(args.timbre_exe)
    if getattr(args, "reshade", False):
        app.config.reshade_enabled = True
    if getattr(args, "no_reshade", False):
        app.config.reshade_enabled = False
    if getattr(args, "preset", None):
        app.config.reshade_preset = str(args.preset)
        app.config.reshade_enabled = True
    if getattr(args, "reshade_shaders", None):
        app.config.reshade_shader_dirs = str(args.reshade_shaders)
    if getattr(args, "reshade_presets", None):
        app.config.reshade_preset_dirs = str(args.reshade_presets)
    if getattr(args, "no_reshade_chain", False):
        app.config.reshade_overtone_chain = False
    if getattr(args, "no_reshade_light", False):
        app.config.reshade_light_for_overtone = False


def _command_name(args: argparse.Namespace) -> str:
    for name in (
        "check",
        "deploy",
        "launch",
        "switch",
        "prepare",
        "bootstrap",
        "portable_check",
        "diagnose",
        "status",
        "restore_baseline",
        "logs",
        "filters",
        "mods",
        "mods_sync",
        "mods_import",
        "mod_enable",
        "mod_disable",
    ):
        if getattr(args, name, None):
            return name
    return "gui"


def _json_print(data: object) -> None:
    text = json.dumps(data, ensure_ascii=False, indent=2)
    try:
        print(text)
    except UnicodeEncodeError:
        # A Chinese console is GBK and mod names may carry Korean kana or
        # other code points it cannot encode.  Emit an equivalent ASCII JSON
        # instead of failing the whole command.
        print(json.dumps(data, ensure_ascii=True, indent=2))


def log_locations(app: Application | None = None) -> dict[str, object]:
    startup = startup_log.log_path()
    dirs = [str(d) for d in startup_log.candidate_dirs()]
    files: list[str] = []
    seen: set[str] = set()
    roots: list[Path] = [Path(d) for d in dirs]
    if app is not None:
        try:
            roots.insert(0, Path(app.paths.logs))
        except Exception:
            pass
    for root in roots:
        try:
            if not root.is_dir():
                continue
            for item in sorted(root.iterdir()):
                if item.is_file():
                    key = str(item).lower()
                    if key not in seen:
                        seen.add(key)
                        files.append(str(item))
        except OSError:
            continue
    return {
        "startup_log": str(startup) if startup else "",
        "startup_log_dir": str(startup_log.log_dir() or ""),
        "startup_dirs": dirs,
        "files": files,
    }


def _wait_for_elevated_child(timeout: float = 10.0, show_fatal: bool = True) -> bool:
    """Wait for the elevated process to write a new startup marker.

    The parent process is invisible (windowed build), so if the child dies on
    load the double-click looks like "nothing happened".  Poll last-run.json
    for a different session and surface a dialog when it never appears.
    """
    import json
    import time

    directory = startup_log.log_dir()
    if directory is None:
        return True
    marker = directory / "last-run.json"
    try:
        before = marker.stat().st_mtime_ns
    except OSError:
        before = -1
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            data = json.loads(marker.read_text(encoding="utf-8"))
            if data.get("session") != startup_log.SESSION:
                startup_log.log(
                    f"gui: 提权子进程已启动 phase={data.get('phase')} pid={data.get('pid')}"
                )
                return True
        except (OSError, ValueError):
            pass
        time.sleep(0.4)
    startup_log.log(f"gui: 提权子进程 {timeout:.0f} 秒内没有写出启动日志", "ERROR")
    if show_fatal:
        startup_log.show_fatal_box(
            "启动器没有继续运行",
            "以管理员身份启动的进程没有写出任何日志，可能被安全软件拦截。\n\n"
            f"日志目录：{directory}\n"
            "请把 startup.log / last-run.json 发回。",
        )
    return False


def _run_gui(app: Application, argv: list[str] | None = None) -> int:
    import ctypes
    import os

    from .core.win32 import SingleInstance, is_admin, relaunch_self_as_admin

    startup_log.mark_phase("gui-start")
    try:
        startup_log.log(f"gui: is_admin={is_admin()} no_elevate={os.environ.get('WUWA_NO_ELEVATE')}")
        if not is_admin() and os.environ.get("WUWA_NO_ELEVATE") != "1":
            result = relaunch_self_as_admin(["--gui", *(argv or [])])
            startup_log.log(f"gui: 提权重启 ShellExecuteW={result}")
            if result > 32:
                startup_log.mark_phase("gui-elevated-child")
                if os.environ.get("WUWA_NO_CHILD_WAIT") != "1":
                    if _wait_for_elevated_child(timeout=20.0, show_fatal=False):
                        return 0
                    # UAC was ignored/dismissed.  Leaving no window at all made
                    # the double-click look broken; keep running unelevated and
                    # let the F7 menu's "以管理员重启" release the mutex and retry.
                    startup_log.log(
                        "gui: UAC 未确认，继续以当前权限运行", "WARNING"
                    )
                else:
                    return 0
            else:
                startup_log.log("gui: 提权未成功，继续以当前权限运行", "WARNING")
        instance = SingleInstance(APP_MUTEX)
        startup_log.log(f"gui: 单实例 already_running={instance.already_running}")
        if instance.already_running:
            ctypes.windll.user32.MessageBoxW(
                None,
                "鸣潮 DX12 Mod 启动器已经在运行。",
                APP_NAME,
                0x40,
            )
            instance.close()
            return 0
    except BaseException as exc:
        startup_log.log_exception(exc, "GUI 启动前置检查失败")
        raise

    app.app_mutex = instance
    try:
        app.run_gui()
        return 0
    except BaseException as exc:
        log_error("图形界面运行失败", exc)
        archive = None
        try:
            from .core.diag_bundle import emergency_diagnostics

            archive = emergency_diagnostics(
                f"图形界面崩溃: {type(exc).__name__}: {exc}", app
            )
        except BaseException as inner:
            startup_log.log_exception(inner, "崩溃后导出诊断失败")
        startup_log.show_fatal_box(
            "启动器崩溃",
            f"{type(exc).__name__}: {exc}\n\n"
            f"日志: {startup_log.log_path()}\n"
            f"诊断包: {archive or '未生成'}",
        )
        return 1
    finally:
        instance.close()


def _dispatch(
    app: Application, args: argparse.Namespace, argv: list[str] | None
) -> int:
    if args.check:
        report = check_environment(app.config)
        _json_print(report.to_dict())
        return 0

    if args.bootstrap:
        if app.bootstrap is None:
            raise AppError(
                "E039",
                "当前不是便携版运行",
                hint="设置 WUWA_PORTABLE=1 或在便携目录中运行",
            )
        result = app.ensure_ready(lambda message: print(message, flush=True))
        _json_print(result or {"bootstrapped": app.config.bootstrapped})
        return 0

    if args.diagnose:
        from .core.diag_bundle import build_diagnostics, emergency_diagnostics

        reason = "命令行 --diagnose"
        archive = None
        try:
            archive = build_diagnostics(app, reason=reason)
        except BaseException as exc:
            log_error("完整诊断导出失败，改用应急导出", exc)
            archive = emergency_diagnostics(f"{reason}（完整导出失败）", app)
        _json_print(
            {
                "diagnostics": str(archive) if archive else "",
                "startup_log": str(startup_log.log_path() or ""),
                "logs": log_locations(app)["files"],
            }
        )
        return 0 if archive else 1

    if args.portable_check:
        from .core.mods import count_mods
        from .core.payload import PayloadStore

        p = app.portable
        report: dict[str, object] = {
            "portable": p is not None,
            "root": str(p.root) if p else "",
            "payload": str(p.payload) if p else "",
            "data": str(p.data) if p else "",
            "payload_present": bool(p and (p.payload / "XXMI").is_dir()),
            "game": app.config.game_root,
            "wwmi": app.config.wwmi_dir,
            "bootstrapped": app.config.bootstrapped,
        }
        if p is not None and p.manifest.is_file():
            manifest = PayloadStore(p.payload).manifest()
            report["payload_version"] = manifest.version
        if app.config.wwmi_dir:
            report["mods"] = count_mods(Path(app.config.wwmi_dir) / "Mods").to_dict()
        _json_print(report)
        return 0

    if (
        args.mods
        or args.mods_sync
        or args.mods_import
        or args.mod_enable
        or args.mod_disable
    ):
        from .core.overtone_mods import OvertoneModLibrary

        wwmi_dir = app.config.wwmi_dir
        if not wwmi_dir:
            report = check_environment(app.config)
            wwmi_dir = str(report.wwmi.path) if report.wwmi.path else ""
        library = OvertoneModLibrary.discover(
            app.config,
            wwmi_dir=wwmi_dir or None,
        )
        if library is None:
            raise AppError(
                ErrorCode.OVERTONE_MOD_PROFILE,
                "未找到 Overtone Mod 库",
                hint=(
                    "先以 Overtone 模式启动一次游戏，让 Overtone 生成 "
                    "overtone.profile.toml；或用 --overtone-library 指定目录"
                ),
            )
        output: dict[str, object] = {
            "library": str(library.root),
            "profile": str(library.profile),
        }
        selectors = [
            (name, True) for name in (args.mod_enable or [])
        ] + [(name, False) for name in (args.mod_disable or [])]
        if selectors:
            changes: list[dict[str, object]] = []
            for name, enabled in selectors:
                try:
                    changes.append(
                        library.set_enabled(name, enabled).to_dict()
                    )
                except AppError as exc:
                    changes.append(
                        {"selector": name, "error": str(exc), "code": exc.code}
                    )
            output["changes"] = changes
        if args.mods_sync:
            try:
                output["sync"] = library.sync_from_prefix().to_dict()
            except AppError as exc:
                output["sync"] = {"error": str(exc), "code": exc.code}
        if args.mods_import:
            from .core.overtone_import import run_intake

            output["intake"] = run_intake(
                app.config,
                restart=bool(args.restart_timbre),
                bundled=app.timbre_bundle,
                state_path=app.paths.base / "overtone-intake.json",
                close_after=True,
            ).to_dict()
        if args.mods:
            output["status"] = library.status()
        _json_print(output)
        return 0

    if args.prepare:
        _json_print(app.dual_mode.prepare())
        return 0

    if args.status:
        _json_print(app.dual_mode.status())
        return 0

    if args.filters:
        from .core.reshade_filters import ReshadeFilters, ensure_light_preset

        report = check_environment(app.config)
        if report.game is None:
            raise AppError("E001", "未检测到游戏目录", hint="用 --game-root 指定")
        filters = ReshadeFilters(
            app.config,
            report.game,
            app.config.wwmi_dir or None,
        )
        _json_print(
            {
                "enabled": filters.enabled,
                "chain_overtone": filters.chain_overtone,
                "resolved_preset": str(filters.resolve_preset() or ""),
                "light_for_overtone": filters.light_preset_enabled(),
                "light_preset": str(
                    ensure_light_preset(filters.presets_dir)
                    if filters.light_preset_enabled()
                    else ""
                ),
                "presets": [item.to_dict() for item in filters.list_presets()],
                "shader_roots": [str(p) for p in filters.shader_roots()],
                "texture_roots": [str(p) for p in filters.texture_roots()],
                "ini": {
                    "dx11": str(filters.ini_path("dx11") or ""),
                    "dx12": str(filters.ini_path("dx12") or ""),
                },
                "chain": filters.chain_status(),
            }
        )
        return 0

    if args.restore_baseline:
        app.dual_mode.require_admin = False
        _json_print(
            app.dual_mode.restore_baseline(
                on_status=lambda message: print(message, flush=True)
            )
        )
        return 0

    if args.rollback:
        _json_print(
            app.rollback_first_run(
                on_status=lambda message: print(message, flush=True)
            )
        )
        return 0

    if args.switch:
        if app.portable is not None:
            ready = app.ensure_ready(lambda message: print(message, flush=True))
            if isinstance(ready, dict) and ready.get("hint"):
                print(ready["hint"], flush=True)
        if args.no_launch:
            app.dual_mode.require_admin = False
        _json_print(
            app.dual_mode.switch(
                args.switch,
                launch=not args.no_launch,
                on_status=lambda message: print(message, flush=True),
            )
        )
        return 0

    if args.deploy:
        report = check_environment(app.config)
        if report.game is None:
            raise AppError("E001", "未检测到游戏目录", hint="用 --game-root 指定")
        if report.wwmi.path is None:
            raise AppError("E003", "未检测到 WWMI 目录", hint="用 --wwmi-dir 指定")
        running, process_name = app.launcher.is_game_running()
        if running:
            raise AppError("E010", f"游戏正在运行（{process_name}）", hint="关闭游戏后再部署")
        result = app.deployer.deploy(
            report.game,
            report.wwmi,
            progress=lambda message, current, total: print(message, flush=True),
            local_zip=args.zip,
        )
        _json_print(
            {
                "addon": result["addon"].to_dict(),
                "archive": result["archive"],
                "addon_dir": result["addon_dir"],
                "wwmi_dir": result["wwmi_dir"],
            }
        )
        return 0

    if args.launch:
        if app.portable is not None:
            ready = app.ensure_ready(lambda message: print(message, flush=True))
            if isinstance(ready, dict) and ready.get("hint"):
                print(ready["hint"], flush=True)
        _json_print(
            app.dual_mode.launch_current(
                on_status=lambda message: print(message, flush=True)
            )
        )
        return 0

    return _run_gui(app, argv)


def main(argv: list[str] | None = None) -> int:
    startup_log.log(f"cli: main argv={argv if argv is not None else sys.argv[1:]!r}")
    parser = build_parser()
    args = parser.parse_args(argv)
    startup_log.log(f"cli: 参数 {vars(args)!r}")
    startup_log.mark_phase("cli-args", command=_command_name(args))

    # Medium-integrity Timbre worker: started by an elevated bridge with the
    # explorer token.  It must not construct Application or run the bridge.
    if getattr(args, "timbre_worker", None):
        from .core.timbre_worker import run_worker

        return run_worker(Path(args.timbre_worker))

    # Medium-integrity Timbre host: started by an elevated launcher so
    # Timbre's WebView2 can create its browser process / DevTools port.
    if getattr(args, "timbre_host", None):
        from .core.timbre_host import run_host

        return run_host(Path(args.timbre_host))

    # The background bridge must not construct Application (that would take
    # the single-instance mutex and try to relaunch elevated).  It is spawned
    # detached by OvertoneLauncher and exits when the game does.
    if getattr(args, "overtone_bridge", False):
        from .core.overtone_bridge import BridgeOptions, run_bridge

        if not args.bridge_library:
            startup_log.log("cli: --overtone-bridge 缺少 --bridge-library", "ERROR")
            return 2
        return run_bridge(
            BridgeOptions(
                library=Path(args.bridge_library),
                game_pid=int(args.bridge_game_pid or 0),
                game_root=str(args.bridge_game_root or ""),
                state_path=Path(args.bridge_state) if args.bridge_state else None,
                cache_root=Path(args.bridge_cache) if args.bridge_cache else None,
                timbre_dir=Path(args.bridge_timbre) if args.bridge_timbre else None,
                interval_ms=int(args.bridge_interval_ms or 400),
                intake_timeout=float(args.bridge_intake_timeout or 180.0),
                idle_hours=float(args.bridge_idle_hours or 12.0),
                shadow_intake=not bool(getattr(args, "no_bridge_intake", False)),
                official=bool(getattr(args, "bridge_official", False)),
            )
        )

    if args.logs:
        _json_print(log_locations(None))
        return 0

    try:
        app = Application()
    except BaseException as exc:
        startup_log.log_exception(exc, "Application 初始化失败")
        if args.diagnose:
            from .core.diag_bundle import emergency_diagnostics

            archive = emergency_diagnostics(
                f"Application 初始化失败: {type(exc).__name__}: {exc}"
            )
            _json_print(
                {
                    "diagnostics": str(archive) if archive else "",
                    "startup_log": str(startup_log.log_path() or ""),
                    "error": f"{type(exc).__name__}: {exc}",
                }
            )
            return 0 if archive else 1
        raise

    _apply_overrides(app, args)
    if app.startup_error:
        print(str(app.startup_error), file=sys.stderr)
        startup_log.log(f"配置读取失败: {app.startup_error}", "WARNING")

    try:
        return _dispatch(
            app, args, list(argv) if argv is not None else list(sys.argv[1:])
        )
    except AppError as exc:
        log_error(f"命令 {_command_name(args)} 失败", exc)
        print(str(exc), file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        startup_log.log("cli: 用户中断", "WARNING")
        return 130
    except BaseException as exc:  # pragma: no cover - last resort
        log_error(f"命令 {_command_name(args)} 未处理的错误", exc)
        archive = None
        if args.diagnose:
            try:
                from .core.diag_bundle import emergency_diagnostics

                archive = emergency_diagnostics(
                    f"命令异常: {type(exc).__name__}: {exc}", app
                )
            except BaseException:
                pass
        print(f"[E999] 未处理的错误：{exc}", file=sys.stderr)
        print(f"日志：{startup_log.log_path()}", file=sys.stderr)
        if archive:
            print(f"诊断包：{archive}", file=sys.stderr)
        return 1
