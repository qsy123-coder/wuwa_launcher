from __future__ import annotations

r"""Probe Timbre's native Tauri IPC surface in an isolated environment.

This is a development tool for the "Timbre native shell" refactor
(docs/overtone-native-shell-plan.md, Phase 0).  It starts a copy of Timbre
hidden in a throw-away APPDATA/LOCALAPPDATA with a stub game folder, talks to
its WebView2 over loopback DevTools, invokes the requested native commands and
writes the raw results to JSON.

It never touches the real game install:
  * the game folder is always a stub created inside the work directory;
  * the Mod library defaults to an empty stub in the work directory;
  * `--library` is used as-is (pass a copy, not the live library);
  * `--keep` preserves the work directory and Timbre logs for inspection.

Examples:
    py -3.12 tools/timbre_probe.py --suite core
    py -3.12 tools/timbre_probe.py --call play_tiers --call 'keep_play_tier {"tier":"hd"}' --call runtime_launcher
    py -3.12 tools/timbre_probe.py --calls-file calls.json --out probe.json --keep
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from wuwa_dx12_launcher.core import timbre_cdp  # noqa: E402

GAME = "wuwa"
PAYLOAD_FILES = (
    "overtone-dxgi.dll",
    "overtone-d3d12.dll",
    "overtone-start.dll",
    "dxcompiler.dll",
    "overtone.settings.json",
    "overtone-d3d12-runtime.dll",
    "overtone-elevated.exe",
)

SUITES: dict[str, list[list[object]]] = {
    "core": [
        ["runtime_standing", None],
        ["runtime_launcher", None],
        ["play_tiers", None],
        ["runtime_settings", None],
        ["runtime_diagnostics", None],
        ["runtime_wanted", None],
        ["last_session", None],
        ["mod_index", None],
        ["installed_mods", None],
        ["describe_library", None],
    ],
    "deploy": [
        ["deploy_runtime", None],
        ["runtime_standing", None],
        ["runtime_launcher", None],
    ],
    "tiers": [
        ["play_tiers", None],
        ["keep_play_tier", {"tier": "hd"}],
        ["runtime_launcher", None],
        ["keep_play_tier", {"tier": "sd"}],
        ["runtime_launcher", None],
    ],
    "mods": [
        ["rescan", None],
        ["library", None],
        ["loadout", None],
        ["presets", None],
        ["installed_mods", None],
        ["mod_index", None],
        ["describe_library", None],
    ],
    "setup": [
        ["game_installs", None],
        ["suggested_library", None],
        ["setup_locate", None],
        ["setup_library_pick", None],
        ["finish_setup", None],
        ["setup_write_keys", None],
    ],
    "updates": [
        ["release_list", {"since": []}],
        ["release_notes", {"ids": []}],
        ["look_at_releases", {"asked": []}],
        ["open_installed", None],
    ],
    "cleanup": [
        ["remove_runtime", None],
        ["clean_runtime_files", None],
        ["runtime_standing", None],
    ],
}


def _default_timbre_dir() -> Path:
    candidates = [
        ROOT / ".build" / "payload" / "timbre",
        Path(r"F:\Timbre"),
    ]
    for candidate in candidates:
        if (candidate / "timbre.exe").is_file():
            return candidate
    return candidates[-1]


def _default_payload_dir() -> Path:
    appdata = os.environ.get("APPDATA", "")
    return Path(appdata) / "Overtone" / "payload" if appdata else ROOT / ".build" / "payload" / "overtone"


def _default_kept_toml() -> Path:
    appdata = os.environ.get("APPDATA", "")
    return Path(appdata) / "com.timbre.app" / "releases" / "kept.toml"


def _default_payload_ini() -> Path:
    appdata = os.environ.get("APPDATA", "")
    return Path(appdata) / "Overtone" / "payload.ini"


def _link_or_copy(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        return
    try:
        os.link(source, target)
    except OSError:
        shutil.copy2(source, target)


def _copy_tree(source: Path, target: Path) -> None:
    target.mkdir(parents=True, exist_ok=True)
    for root, _dirs, files in os.walk(source):
        rel = Path(root).relative_to(source)
        dest_dir = target / rel
        dest_dir.mkdir(parents=True, exist_ok=True)
        for name in files:
            _link_or_copy(Path(root) / name, dest_dir / name)


def stage_environment(
    work: Path,
    timbre_dir: Path,
    payload_dir: Path,
    kept_toml: Path | None,
    payload_ini: Path | None,
    library: Path | None,
) -> dict[str, Path]:
    """Create the isolated appdata/game/library tree under *work*."""
    timbre_out = work / "timbre"
    appdata = work / "appdata"
    localappdata = work / "localappdata"
    game = work / "game"
    mods = library if library is not None else work / "mods"
    for path in (appdata / "Overtone" / "payload", appdata / "com.timbre.app" / "releases",
                 appdata / "com.timbre.app" / "games" / GAME, localappdata, mods):
        path.mkdir(parents=True, exist_ok=True)

    if not (timbre_out / "timbre.exe").is_file():
        _copy_tree(timbre_dir, timbre_out)
    payload_out = appdata / "Overtone" / "payload"
    for name in PAYLOAD_FILES:
        source = payload_dir / name
        if source.is_file():
            _link_or_copy(source, payload_out / name)
    if payload_ini is not None and payload_ini.is_file():
        shutil.copy2(payload_ini, appdata / "Overtone" / "payload.ini")
    if kept_toml is not None and kept_toml.is_file():
        shutil.copy2(kept_toml, appdata / "com.timbre.app" / "releases" / "kept.toml")

    # Stub game: never point probes at the real install.
    for rel in ("Wuthering Waves.exe", "launcher.exe",
                "Client/Binaries/Win64/Client-Win64-Shipping.exe"):
        target = game / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists():
            target.write_bytes(b"MZ")
    (game / "launcherDownloadConfig.json").write_text(
        '{"bundles":{"HD":{"version":"1"},"UHD":{"version":"1"}}}',
        encoding="utf-8",
    )

    (appdata / "Overtone" / "settings.ini").write_text(
        "[Overtone]\nSettings=2\nDefaults=4\nLanguage=zh-CN\n\n"
        "[Game.wuwa]\n"
        f"Library={mods}\n"
        f"Install={game}\n"
        "Organize=0\n\n[Runtime.wuwa]\n",
        encoding="utf-8",
    )
    (appdata / "com.timbre.app" / "games" / GAME / "config.json").write_text(
        json.dumps(
            {
                "mods_root": str(mods),
                "game_folder": str(game),
                "archive_folder": None,
                "loader": {"asked": r"F:\XXMI\WWMI"},
                "tint": [10, 20, 30, 255],
                "enable_on_import": True,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    (appdata / "com.timbre.app" / "config.json").write_text(
        json.dumps(
            {
                "active_game": GAME,
                "games": [GAME],
                "auto_update": False,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    return {
        "timbre": timbre_out,
        "appdata": appdata,
        "localappdata": localappdata,
        "game": game,
        "mods": mods,
    }


def invoke_js(command: str, args: object | None) -> str:
    arg = "undefined" if args is None else json.dumps(args, ensure_ascii=False)
    return (
        "(async()=>{"
        "const sleep=(ms)=>new Promise(r=>setTimeout(r,ms));"
        "for(let i=0;i<100;i++){if(window.__TAURI_INTERNALS__&&"
        "typeof window.__TAURI_INTERNALS__.invoke==='function')break;await sleep(200);}"
        "try{const v=await window.__TAURI_INTERNALS__.invoke("
        + json.dumps(command)
        + ","
        + arg
        + ",{headers:"
        + json.dumps({"timbre-game": GAME})
        + "});return {ok:true,value:v===undefined?null:v};}"
        "catch(e){let s;try{s=JSON.stringify(e)}catch(_){s=String(e)}"
        "return {ok:false,error:s};}"
        "})()"
    )


def parse_calls(args: argparse.Namespace) -> list[list[object]]:
    calls: list[list[object]] = []
    for suite in args.suite or []:
        if suite not in SUITES:
            raise SystemExit(f"unknown suite: {suite}")
        calls.extend(SUITES[suite])
    if args.calls_file:
        data = json.loads(Path(args.calls_file).read_text(encoding="utf-8"))
        if not isinstance(data, list):
            raise SystemExit("calls file must be a JSON list")
        for item in data:
            if isinstance(item, list) and len(item) == 2:
                calls.append([item[0], item[1]])
            elif isinstance(item, dict) and "command" in item:
                calls.append([item["command"], item.get("args")])
            else:
                raise SystemExit(f"bad call entry: {item!r}")
    for raw in args.call or []:
        name, _, rest = raw.strip().partition(" ")
        rest = rest.strip()
        if not name:
            raise SystemExit(f"bad --call: {raw!r}")
        try:
            payload = json.loads(rest) if rest else None
        except json.JSONDecodeError as exc:
            raise SystemExit(f"bad JSON in --call {raw!r}: {exc}") from exc
        calls.append([name, payload])
    return calls


def run_probe(
    *,
    timbre_dir: Path,
    payload_dir: Path,
    kept_toml: Path | None,
    payload_ini: Path | None,
    library: Path | None,
    work: Path,
    calls: list[list[object]],
    call_timeout: float,
    page_timeout: float,
    keep: bool,
) -> dict[str, object]:
    env_tree = stage_environment(
        work, timbre_dir, payload_dir, kept_toml, payload_ini, library
    )
    port = timbre_cdp.free_port()
    env = dict(os.environ)
    env["APPDATA"] = str(env_tree["appdata"])
    env["LOCALAPPDATA"] = str(env_tree["localappdata"])
    env["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"] = (
        f"--remote-debugging-port={port}"
    )
    log_file = env_tree["localappdata"] / "Overtone" / "timbre.log"
    proc = subprocess.Popen(
        [str(env_tree["timbre"] / "timbre.exe")],
        cwd=str(env_tree["timbre"]),
        env=env,
    )
    result: dict[str, object] = {
        "work": str(work),
        "port": port,
        "timbre": str(timbre_dir),
        "payload": str(payload_dir),
        "calls": [],
    }
    try:
        target = timbre_cdp.wait_for_page(port, time.time() + page_timeout)
        result["page_ready"] = target is not None
        if target is not None:
            ws = timbre_cdp._WebSocket(target["webSocketDebuggerUrl"], timeout=30)
            try:
                time.sleep(2.0)
                rows: list[dict[str, object]] = []
                for command, call_args in calls:
                    started = time.monotonic()
                    value = timbre_cdp._evaluate(
                        ws, invoke_js(str(command), call_args),
                        time.time() + call_timeout,
                    )
                    rows.append(
                        {
                            "command": command,
                            "args": call_args,
                            "elapsed_ms": int((time.monotonic() - started) * 1000),
                            "result": value
                            if value is not None
                            else {"ok": False, "error": "probe timeout / no response"},
                        }
                    )
                    if value is None:
                        # The page context may be gone after a crash/timeout;
                        # stop instead of piling up identical failures.
                        break
                result["calls"] = rows
            finally:
                ws.close()
    finally:
        try:
            proc.terminate()
            proc.wait(5)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
        time.sleep(0.5)
        if log_file.is_file():
            try:
                text = log_file.read_text(encoding="utf-8", errors="replace")
                result["timbre_log_tail"] = text[-8000:]
            except OSError:
                pass
        if not keep:
            shutil.rmtree(work, ignore_errors=True)
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--timbre-dir", type=Path, default=_default_timbre_dir())
    parser.add_argument("--payload-dir", type=Path, default=_default_payload_dir())
    parser.add_argument("--kept-toml", type=Path, default=_default_kept_toml())
    parser.add_argument("--payload-ini", type=Path, default=_default_payload_ini())
    parser.add_argument("--library", type=Path, default=None,
                        help="Mod library to use as-is (pass a copy; probes may write to it)")
    parser.add_argument("--work-dir", type=Path, default=None)
    parser.add_argument("--suite", action="append", choices=sorted(SUITES))
    parser.add_argument("--call", action="append", default=[],
                        help="command[' JSON args], e.g. 'keep_play_tier {\"tier\":\"hd\"}'")
    parser.add_argument("--calls-file", type=Path, default=None)
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--call-timeout", type=float, default=45.0)
    parser.add_argument("--page-timeout", type=float, default=90.0)
    parser.add_argument("--keep", action="store_true")
    args = parser.parse_args()

    calls = parse_calls(args)
    if not calls:
        calls = SUITES["core"]
    work = (
        args.work_dir
        if args.work_dir
        else Path(tempfile.gettempdir()) / f"timbre-probe-{os.getpid()}"
    )
    if work.exists():
        raise SystemExit(f"work dir already exists: {work}")
    kept = args.kept_toml if args.kept_toml.is_file() else None
    ini = args.payload_ini if args.payload_ini.is_file() else None
    result = run_probe(
        timbre_dir=args.timbre_dir.resolve(),
        payload_dir=args.payload_dir.resolve(),
        kept_toml=kept,
        payload_ini=ini,
        library=args.library.resolve() if args.library else None,
        work=work.resolve(),
        calls=calls,
        call_timeout=args.call_timeout,
        page_timeout=args.page_timeout,
        keep=args.keep,
    )
    text = json.dumps(result, ensure_ascii=False, indent=2, default=str)
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text, encoding="utf-8")
        print(f"wrote {args.out}")
    else:
        print(text)
    failed = [row for row in result.get("calls", []) if not (row.get("result") or {}).get("ok")]
    print(
        f"probe: page_ready={result.get('page_ready')} calls={len(result.get('calls', []))} "
        f"errors={len(failed)}",
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
