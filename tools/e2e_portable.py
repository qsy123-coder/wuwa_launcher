from __future__ import annotations

r"""Automated portable bootstrap / launch check.

Examples:
    python tools\e2e_portable.py --root .build\portable-test --skip-launch
    python tools\e2e_portable.py --root dist\WuWaLauncher
"""

import argparse
import json
import os
import sys
import traceback
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=ROOT / ".build" / "portable-test")
    parser.add_argument("--game-root", type=Path)
    parser.add_argument("--skip-launch", action="store_true")
    parser.add_argument("--force-bundled", action="store_true")
    args = parser.parse_args()

    root = args.root.resolve()
    os.environ["WUWA_PORTABLE"] = "1"
    os.environ["WUWA_PORTABLE_ROOT"] = str(root)

    from wuwa_dx12_launcher.core.bootstrap import BootstrapService
    from wuwa_dx12_launcher.core.config import AppConfig
    from wuwa_dx12_launcher.core.portable_paths import PortablePaths
    from wuwa_dx12_launcher.core.xxmi_security import verify

    report: dict[str, object] = {"root": str(root), "started": datetime.now().isoformat(timespec="seconds")}
    try:
        portable = PortablePaths.create(root)
        portable.ensure()
        config = AppConfig(portable=True, use_bundled_xxmi=args.force_bundled)
        if args.game_root:
            config.game_root = str(args.game_root)
        service = BootstrapService(portable, config)
        result = service.run(progress=lambda message: print(message, flush=True))
        report["bootstrap"] = result.to_dict()

        config_path = portable.data / "config.json"
        if not config_path.is_file():
            raise AssertionError("data/config.json was not written")
        saved = json.loads(config_path.read_text(encoding="utf-8"))
        if not saved.get("bootstrapped"):
            raise AssertionError("config.bootstrapped is false")
        if saved.get("mode") != "dx11":
            raise AssertionError(f"default mode is {saved.get('mode')}, expected dx11")

        xxmi = Path(saved["wwmi_dir"]).parent
        xxmi_config = json.loads((xxmi / "XXMI Launcher Config.json").read_text(encoding="utf-8-sig"))
        importer = xxmi_config["Importers"]["WWMI"]["Importer"]
        public = xxmi / "Resources" / "Security" / "public_key.der"
        if importer.get("extra_libraries"):
            if not verify(public, importer["extra_libraries_signature"], importer["extra_libraries"].encode()):
                raise AssertionError("extra_libraries signature is invalid")
        if xxmi_config.get("Security", {}).get("user_signature"):
            if not verify(public, xxmi_config["Security"]["user_signature"], os.getlogin().encode()):
                raise AssertionError("user_signature is invalid")

        report["xxmi"] = str(xxmi)
        report["mods"] = result.mods_count
        report["baseline_exists"] = (portable.data / "modes" / "baseline").is_dir()
        report["dx12_assets"] = (portable.data / "modes" / "dx12" / "wwmi_dx12.addon64").is_file()

        if not args.skip_launch:
            from wuwa_dx12_launcher.app import Application
            from wuwa_dx12_launcher.core.process_guard import ProcessGuard

            app = Application()
            app.ensure_ready(lambda message: print(message, flush=True))
            first = app.dual_mode.switch("dx11", launch=True, on_status=lambda m: print(m, flush=True))
            report["dx11"] = first
            ProcessGuard().stop()
            second = app.dual_mode.switch("dx12", launch=True, on_status=lambda m: print(m, flush=True))
            report["dx12"] = second
            ProcessGuard().stop()
            third = app.dual_mode.switch("dx11", launch=True, on_status=lambda m: print(m, flush=True))
            report["dx11_again"] = third
            ProcessGuard().stop()
            report["ok"] = True
        else:
            report["ok"] = True
        return 0
    except Exception as exc:
        report["ok"] = False
        report["error"] = f"{type(exc).__name__}: {exc}"
        report["traceback"] = traceback.format_exc()
        print(report["error"], file=sys.stderr)
        return 1
    finally:
        report["finished"] = datetime.now().isoformat(timespec="seconds")
        out = ROOT / "portable-e2e.json"
        out.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        print(f"report: {out}")


if __name__ == "__main__":
    raise SystemExit(main())
