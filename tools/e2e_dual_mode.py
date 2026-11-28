from __future__ import annotations

"""Automated DX11 -> DX12 -> DX11 acceptance harness.

Run elevated (the script re-launches itself through UAC):

    python tools/e2e_dual_mode.py --rounds 1

Without a game launch (file switching / rollback only, no UAC):

    python tools/e2e_dual_mode.py --skip-launch

The harness never clicks UI. It asserts process modules and ReShade.log
markers, stops the game between modes, and always restores the frozen
DX11 baseline in a finally block.
"""

import argparse
import ctypes
import json
import subprocess
import sys
import time
import traceback
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from wuwa_dx12_launcher.app import Application  # noqa: E402
from wuwa_dx12_launcher.core.process_guard import ProcessGuard  # noqa: E402
from wuwa_dx12_launcher.core.win32 import is_admin  # noqa: E402

LOG_PATH = ROOT / "e2e-dual-mode.log"
QUIET = False


def elevate() -> int:
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    shell32.ShellExecuteW.argtypes = [
        ctypes.c_void_p,
        ctypes.c_wchar_p,
        ctypes.c_wchar_p,
        ctypes.c_wchar_p,
        ctypes.c_wchar_p,
        ctypes.c_int,
    ]
    shell32.ShellExecuteW.restype = ctypes.c_void_p
    params = subprocess.list2cmdline([str(Path(__file__).resolve()), *sys.argv[1:], "--elevated"])
    result = shell32.ShellExecuteW(
        None, "runas", sys.executable, params, str(ROOT), 1
    )
    return int(result) if result else 0


def log(message: str) -> None:
    line = f"[{datetime.now().strftime('%H:%M:%S')}] {message}"
    try:
        with LOG_PATH.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")
    except OSError:
        pass
    if not QUIET:
        try:
            print(line, flush=True)
        except (OSError, ValueError):
            pass


def assert_dx11(result: dict) -> None:
    if result.get("mode") != "dx11":
        raise AssertionError(f"expected dx11 result, got {result.get('mode')}")
    modules = [str(item).lower() for item in result.get("modules", [])]
    if not any("wwmi\\d3d11.dll" in item for item in modules):
        raise AssertionError("WWMI d3d11.dll not observed in game modules")
    if not any("reshade\\d3d12.dll" in item for item in modules):
        raise AssertionError("ReShade d3d12.dll not observed in game modules")
    tail = str(result.get("log_tail", "")).lower()
    if "renodx" not in tail:
        raise AssertionError("RenoDX marker not observed in ReShade.log tail")


def assert_dx12(result: dict) -> None:
    if result.get("mode") != "dx12":
        raise AssertionError(f"expected dx12 result, got {result.get('mode')}")
    tail = str(result.get("log_tail", "")).lower()
    if "wwmi_dx12.addon64" not in tail and "wwmi-dx12" not in tail:
        raise AssertionError("wwmi-dx12 add-on marker not observed in ReShade.log tail")


def wait_frame_evidence(pid: int | None, seconds: float) -> dict:
    """Observe RenoDX DLSS SR creation and DLSS-G modules without failing."""
    from wuwa_dx12_launcher.core.win32 import get_process_module_paths

    log_path = Path(r"F:\XXMI\WWMI\reshade\ReShade.log")
    deadline = time.monotonic() + max(0.0, seconds)
    frame_modules: list[str] = []
    sr_created = False
    tail = ""
    while time.monotonic() < deadline:
        if log_path.is_file():
            text = log_path.read_text(encoding="utf-8", errors="ignore")
            tail = text[-20000:]
            sr_created = "observed NVIDIA SR create" in text
        if pid:
            modules = get_process_module_paths(pid)
            frame_modules = [
                item
                for item in modules
                if Path(item).name.lower() in {"nvngx_dlssg.dll", "sl.dlss_g.dll"}
            ]
        if sr_created and len(frame_modules) >= 2:
            break
        time.sleep(2.0)
    return {
        "sr_created": sr_created,
        "frame_modules": frame_modules,
        "log_tail": tail[-2000:],
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--rounds", type=int, default=1)
    parser.add_argument("--skip-launch", action="store_true")
    parser.add_argument(
        "--frame-wait",
        type=float,
        default=0.0,
        help="seconds to observe RenoDX SR create / DLSS-G modules after DX11 launch",
    )
    parser.add_argument("--elevated", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--quiet", action="store_true", help="log to file only")
    parser.add_argument("--game-root", type=Path)
    parser.add_argument("--wwmi-dir", type=Path)
    parser.add_argument("--xxmi", type=Path)
    args = parser.parse_args()
    global QUIET
    QUIET = bool(args.quiet or args.elevated)
    if args.elevated:
        try:
            LOG_PATH.write_text("", encoding="utf-8")
        except OSError:
            pass

    if not args.skip_launch and not args.elevated and not is_admin():
        code = elevate()
        if code > 32:
            log("elevated runner started")
            return 0
        log(f"elevation failed: ShellExecuteW={code}")
        return 2

    app = Application()
    if args.game_root:
        app.config.game_root = str(args.game_root)
    if args.wwmi_dir:
        app.config.wwmi_dir = str(args.wwmi_dir)
    if args.xxmi:
        app.config.xxmi_exe = str(args.xxmi)
    if args.skip_launch:
        app.dual_mode.require_admin = False

    report: dict[str, object] = {
        "started": datetime.now().isoformat(timespec="seconds"),
        "skip_launch": args.skip_launch,
        "rounds": [],
        "ok": False,
    }
    failures: list[str] = []

    try:
        log("prepare: freeze DX11 baseline / DX12 assets")
        report["prepare"] = app.dual_mode.prepare()
        log("restore baseline before test")
        app.dual_mode.restore_baseline(on_status=log)

        for index in range(1, max(1, args.rounds) + 1):
            round_report: dict[str, object] = {"round": index}
            log(f"round {index}: DX11")
            dx11_first = app.dual_mode.switch("dx11", launch=not args.skip_launch, on_status=log)
            round_report["dx11_first"] = dx11_first
            if not args.skip_launch:
                first_result = dx11_first.get("result", {})
                assert_dx11(first_result)
                if args.frame_wait > 0:
                    log(f"observing DLSS frame-generation evidence for {args.frame_wait:.0f}s")
                    round_report["frame_evidence"] = wait_frame_evidence(
                        first_result.get("pid"), args.frame_wait
                    )
            ProcessGuard().stop()

            log(f"round {index}: DX12")
            dx12 = app.dual_mode.switch("dx12", launch=not args.skip_launch, on_status=log)
            round_report["dx12"] = dx12
            if not args.skip_launch:
                assert_dx12(dx12.get("result", {}))
            ProcessGuard().stop()

            log(f"round {index}: DX11 again (rollback check)")
            dx11_second = app.dual_mode.switch("dx11", launch=not args.skip_launch, on_status=log)
            round_report["dx11_second"] = dx11_second
            if not args.skip_launch:
                assert_dx11(dx11_second.get("result", {}))
            ProcessGuard().stop()

            status = app.dual_mode.status()
            round_report["status"] = status
            if status.get("detected_mode") != "dx11":
                raise AssertionError(f"final detected mode is {status.get('detected_mode')}")
            # Engine.ini and XXMI Launcher Config.json are legitimately
            # rewritten by the game/XXMI during a launch. Assert the
            # mode-defining files and the absence of DX12-only files.
            critical = [
                item
                for item in status.get("dx11_problems", [])
                if any(
                    key in item
                    for key in ("dxgi.dll", "d3d12.dll", "ReShade.ini", "wwmi_dx12")
                )
            ]
            if critical:
                raise AssertionError(f"DX11 mode files incomplete: {critical}")
            report["rounds"].append(round_report)
            log(f"round {index}: ok")

        report["ok"] = True
        return 0
    except Exception as exc:
        failures.append(f"{type(exc).__name__}: {exc}")
        report["traceback"] = traceback.format_exc()
        log(f"FAILED: {exc}")
        return 1
    finally:
        try:
            ProcessGuard().stop()
        except Exception:
            pass
        try:
            log("finally: restore frozen DX11 baseline")
            report["final_restore"] = app.dual_mode.restore_baseline(on_status=log)
        except Exception as exc:
            failures.append(f"final restore: {type(exc).__name__}: {exc}")
        report["failures"] = failures
        report["finished"] = datetime.now().isoformat(timespec="seconds")
        out = app.paths.logs / (
            "e2e-dual-mode-" + datetime.now().strftime("%Y%m%d-%H%M%S") + ".json"
        )
        out.write_text(
            json.dumps(report, ensure_ascii=False, indent=2, default=str),
            encoding="utf-8",
        )
        log(f"report: {out}")


if __name__ == "__main__":
    raise SystemExit(main())
