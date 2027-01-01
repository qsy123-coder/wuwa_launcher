from __future__ import annotations

r"""Stage a portable payload from an installed XXMI tree.

Example:
    python tools/build_payload.py \
        --xxmi-root F:\XXMI \
        --win64 "F:\Wuthering Waves\Wuthering Waves Game\Client\Binaries\Win64" \
        --output .build/payload

The output is copied next to WuWaLauncher.exe by build_portable.ps1.
"""

import argparse
import hashlib
import json
import os
import shutil
import sys
import zipfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from wuwa_dx12_launcher.core.dlss5_config import seed_dlss5_config  # noqa: E402
from wuwa_dx12_launcher.core.errors import AppError  # noqa: E402
from wuwa_dx12_launcher.core import timbre_update, update_network  # noqa: E402
from wuwa_dx12_launcher.core.timbre_client import BASELINE_PAYLOAD_FILES  # noqa: E402
from wuwa_dx12_launcher.core.overtone_mode import (  # noqa: E402
    OVERTONE_PINS,
    OVERTONE_VERSION,
    verify_payload,
)
from wuwa_dx12_launcher.core.reshade_config import sanitize_reshade_ini  # noqa: E402



def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


ZH_ZIP_DIR = ROOT / "overtone_汉化"
ZH_MARKERS = ("简中", "简体中文")


def find_overtone_zh_zip(version: str = OVERTONE_VERSION) -> Path | None:
    """Newest zh-CN Overtone patch zip for *version* in ``overtone_汉化``."""
    if not ZH_ZIP_DIR.is_dir():
        return None
    found: list[Path] = []
    for item in ZH_ZIP_DIR.glob("*.zip"):
        name = item.name
        if not any(marker in name for marker in ZH_MARKERS):
            continue
        if version not in name:
            continue
        found.append(item)
    if not found:
        return None
    return max(found, key=lambda path: path.stat().st_mtime)


def stage_overtone_zh(
    target: Path, zip_path: Path, version: str = OVERTONE_VERSION
) -> dict[str, object]:
    """Swap the staged Overtone host and settings for a zh-CN patch build.

    Older fan patch zips hold the patched ``dxgi.dll`` (Chinese strings
    compiled in) and the matching ``overtone.settings.json`` with its
    ``translations`` table.  Only those two files change.  The pinned
    26.1223.0 official payload needs no patch: its host and settings table
    already carry zh-CN, selected by ``[Overtone] Language=zh-CN``.
    """
    with zipfile.ZipFile(zip_path) as archive:
        members: dict[str, str] = {}
        for name in archive.namelist():
            if name.endswith("/"):
                continue
            members[Path(name).name] = name
        dll_name = next((n for n in members if n.lower() == "dxgi.dll"), "")
        json_name = next(
            (n for n in members if n.lower() == "overtone.settings.json"), ""
        )
        if not dll_name or not json_name:
            raise SystemExit(f"overtone: {zip_path.name} 缺少 dxgi.dll / overtone.settings.json")
        dll = archive.read(members[dll_name])
        settings = archive.read(members[json_name])

    if b"zh-CN" not in dll:
        raise SystemExit(f"overtone: {zip_path.name} 的 dxgi.dll 不含 zh-CN 字符串")
    if version.encode("ascii") not in dll:
        raise SystemExit(f"overtone: {zip_path.name} 的 dxgi.dll 不是 Overtone {version}")
    try:
        table = json.loads(settings.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SystemExit(f"overtone: {zip_path.name} 的 settings JSON 无法解析：{exc}") from exc
    zh = (table.get("translations") or {}).get("zh-CN") or {}
    if not isinstance(zh, dict) or not zh:
        raise SystemExit(f"overtone: {zip_path.name} 的 settings 没有 translations.zh-CN")

    target.mkdir(parents=True, exist_ok=True)
    for name, data in (
        ("overtone-dxgi.dll", dll),
        ("overtone.settings.json", settings),
    ):
        temp = target / f".{name}.tmp"
        temp.write_bytes(data)
        os.replace(temp, target / name)
    return {
        "version": version,
        "zh_keys": len(zh),
        "dxgi_sha256": hashlib.sha256(dll).hexdigest(),
        "settings_sha256": hashlib.sha256(settings).hexdigest(),
    }


STRAY_SUFFIXES = (".log", ".bak", ".tmp", ".dmp", ".mdmp", ".old", ".orig")


def is_stray_name(name: str) -> bool:
    """Build-machine leftovers that must never ship to users."""
    lower = name.lower()
    return (
        lower.endswith(STRAY_SUFFIXES)
        or ".bak." in lower
        or ".before-" in lower
        or ".prev.log" in lower
        or lower.startswith("_dlss5-backup")
    )


def ignore_factory(root: Path, exclude_names: set[str], exclude_parts: set[str]):
    def ignore(directory: str, names: list[str]) -> set[str]:
        current = Path(directory)
        ignored: set[str] = set()
        for name in names:
            lower = name.lower()
            if lower in exclude_names:
                ignored.add(name)
                continue
            if is_stray_name(name):
                ignored.add(name)
                continue
            if any(part.lower() in exclude_parts for part in current.relative_to(root).parts):
                ignored.add(name)
        return ignored

    return ignore


def copy_tree(source: Path, target: Path, exclude_names: set[str], exclude_parts: set[str]) -> None:
    if not source.is_dir():
        return
    shutil.copytree(
        source,
        target,
        dirs_exist_ok=True,
        ignore=ignore_factory(source, exclude_names, exclude_parts),
    )


def write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=4, ensure_ascii=False), encoding="utf-8")


def sanitize_xxmi_config(source_config: Path, target_config: Path) -> None:
    if source_config.is_file():
        try:
            data = json.loads(source_config.read_text(encoding="utf-8-sig"))
        except Exception:
            data = {}
    else:
        data = {}
    launcher = data.setdefault("Launcher", {})
    launcher["active_importer"] = "WWMI"
    launcher["enabled_importers"] = ["WWMI"]
    launcher["auto_update"] = False
    launcher.setdefault("locale", "CN")
    security = data.setdefault("Security", {})
    security["user_signature"] = ""
    wrappers = data.setdefault("Importers", {})
    for importer_id, wrapper in wrappers.items():
        if not isinstance(wrapper, dict):
            continue
        importer = wrapper.setdefault("Importer", {})
        importer["importer_folder"] = "WWMI/"
        importer["game_folder"] = ""
        importer["shortcut_deployed"] = False
        importer["launch_count"] = 0
        importer["deployed_migoto_signatures"] = {}
        importer["extra_libraries"] = ""
        importer["extra_libraries_signature"] = ""
        for key in list(importer):
            if key.endswith("_warned"):
                importer[key] = False
    write_json(target_config, data)


def find_dx12_source(win64: Path | None) -> Path | None:
    candidates: list[Path] = []
    if win64 is not None:
        candidates.append(win64)
    backups = Path.home() / "AppData" / "Roaming" / "WuWaDX12Launcher" / "backups"
    if backups.is_dir():
        for root in sorted(backups.glob("pre-restore-*"), reverse=True):
            candidate = root / "Win64"
            if candidate.is_dir():
                candidates.append(candidate)
    for candidate in candidates:
        if (candidate / "wwmi_dx12.addon64").is_file():
            return candidate
    return None


TIMBRE_UPDATER_REPO = b"tonewright/overtone-releases"
TIMBRE_UPDATER_DISABLED = b"tonewright/overtone-disabled"  # same length


def pin_timbre_updater(path: Path) -> int:
    """Point Timbre's self-updater at a repository that does not exist.

    Timbre silently updated itself from 26.1130.2 to 26.1201.0 during intake
    runs; that also rewrote the mod library to description format 66 and
    replaced the paired Overtone payload, while this release pins runtime
    26.1130.2 and the zh-CN build.  The same-length dead repository makes the
    version check fail quietly, so only a new launcher release moves either.
    """
    data = path.read_bytes()
    count = data.count(TIMBRE_UPDATER_REPO)
    if count:
        path.write_bytes(data.replace(TIMBRE_UPDATER_REPO, TIMBRE_UPDATER_DISABLED))
    return count


def stage_indexed_runtime(source: Path, dest: Path, timbre: Path | None) -> str:
    """Stage a complete release, preserving the signed index byte for byte."""
    index = source / "kept.toml"
    if not index.exists():
        index = Path(os.environ.get("APPDATA", "")) / "com.timbre.app/releases/kept.toml"
    if not index.is_file():
        raise SystemExit("Overtone: 缺少与运行时匹配的 kept.toml")
    text = index.read_text(encoding="utf-8")
    version = update_network.read_runtime_changes_version(source / "changes.toml")
    release = update_network.find_runtime_release(text)
    if not version or not release or version != release["version"]:
        raise SystemExit("Overtone: changes.toml 与发布索引最新版本不一致")
    expected = update_network.parse_latest_products(text).get("timbre")
    if not timbre or not expected or timbre_update.display_version(timbre / "timbre.exe") != expected:
        raise SystemExit(f"Timbre: 请指定索引对应的 {expected} 版本目录")
    pins = {
        "dxcompiler.dll": OVERTONE_PINS["dxcompiler.dll"],
        "dxilconv.dll": "ade050346c400531230cc1b206ae866c759e50c53474ceead0ff8604db5a9d96",
        "d3d10warp.dll": "bb8ee56fd0f7ee665abb61178301e612181e5e2f57af0e5ab64e456b8f1a8c4f",
    }
    for entry in release["files"]:
        name = entry["name"]
        if name not in BASELINE_PAYLOAD_FILES:
            raise SystemExit(f"Overtone: 未识别的发布文件 {name}")
        pins[name] = entry["sha256"]
    required = {"changes.toml", "overtone-d3d12-runtime.dll", "overtone.settings.json"}
    if not required.issubset(pins):
        raise SystemExit("Overtone: 发布索引缺少必需文件")
    for name, digest in pins.items():
        path = source / name
        if not path.is_file() or sha256_file(path) != digest:
            raise SystemExit(f"Overtone {version}: {name} 缺失或 SHA-256 不匹配")
    dest.mkdir(parents=True, exist_ok=True)
    for name in pins:
        shutil.copy2(source / name, dest / name)
    shutil.copy2(index, dest / "kept.toml")
    shutil.copy2(ROOT / "assets/overtone/payload.ini", dest / "payload.ini")
    return version


def build_payload(
    xxmi_root: Path,
    win64: Path | None,
    output: Path,
    with_shaders: bool,
    overtone_payload: Path | None = None,
    timbre_dir: Path | None = None,
    overtone_zh: Path | None = None,
    dlss5_nr_dir: Path | None = None,
) -> Path:
    if output.exists():
        shutil.rmtree(output)
    xxmi_out = output / "XXMI"
    xxmi_out.mkdir(parents=True)

    # Bundled 7-Zip for dropped .exe/zip/rar/7z Mod packages (self-extracting
    # community packages are parsed as archives, never executed).  Keeping a
    # fixed copy avoids depending on a system installation and lets extraction
    # pass the built-in password non-interactively.
    seven_src = ROOT / "assets" / "7z"
    seven_out = output / "7z"
    seven_out.mkdir(parents=True, exist_ok=True)
    for name in ("7z.exe", "7z.dll", "7-zip.dll", "License.txt"):
        source = seven_src / name
        if source.is_file():
            shutil.copy2(source, seven_out / name)
        elif name in ("7z.exe", "7z.dll", "7-zip.dll"):
            print(f"WARNING: missing bundled 7z asset {source}", file=sys.stderr)
    print(f"7z: staged from {seven_src}", file=sys.stderr)

    common_exclude = {
        "security",
        "backups",
        "shadercache",
        "cache",
        "tmp",
        "mods",
        ".git",
        "__pycache__",
        "logs",
    }
    # Resources / Bin + Packages are required; keep config out of the way.
    for name in ("Resources", "Locale", "Themes"):
        copy_tree(xxmi_root / name, xxmi_out / name, common_exclude, {"security"})
    for name in ("3dmloader.dll", "d3d11.dll", "d3dcompiler_47.dll", "Manifest.json"):
        source = xxmi_root / name
        if source.is_file():
            shutil.copy2(source, xxmi_out / name)

    wwmi_src = xxmi_root / "WWMI"
    wwmi_out = xxmi_out / "WWMI"
    wwmi_out.mkdir(parents=True)
    for name in (
        "Core",
        "ShaderFixes",
        "d3dx.ini",
        "d3dx_user.ini",
        "d3d11.dll",
        "d3dcompiler_47.dll",
        "README.md",
    ):
        source = wwmi_src / name
        if source.is_dir():
            copy_tree(source, wwmi_out / name, common_exclude, set())
        elif source.is_file():
            shutil.copy2(source, wwmi_out / name)
    (wwmi_out / "Mods").mkdir(exist_ok=True)
    (wwmi_out / "ShaderCache").mkdir(exist_ok=True)

    reshade_src = wwmi_src / "reshade"
    if reshade_src.is_dir():
        for item in reshade_src.iterdir():
            name = item.name
            if name.lower() in {"reshade-shaders", "cache"} and not with_shaders:
                continue
            if name.lower().endswith((".log", ".png")) or is_stray_name(name):
                continue
            lowered = name.lower()
            # Ship exactly one DLSS neural-rendering add-on.
            if lowered.startswith(("renodx-dlss", "dlss5-feed", "optiscaler")) and lowered != "renodx-dlss5.addon64":
                continue
            if item.is_dir():
                copy_tree(item, wwmi_out / "reshade" / name, common_exclude, set())
            else:
                (wwmi_out / "reshade").mkdir(parents=True, exist_ok=True)
                shutil.copy2(item, wwmi_out / "reshade" / name)

    # The source tree lives on the build machine; its ReShade.ini may point at
    # absolute F:\XXMI paths and a personal preset that no user PC has.
    for change in sanitize_reshade_ini(
        wwmi_out / "reshade" / "ReShade.ini", force_relative=True
    ):
        print(f"sanitized ReShade.ini: {change}", file=sys.stderr)
    if seed_dlss5_config(wwmi_out / "reshade" / "ReShade.ini", force=True):
        print("seeded [RenoDX.DLSS5] section", file=sys.stderr)

    # One NR runtime per GPU generation; the launcher installs the matching one
    # and leaves an existing generation-specific DLL alone when it cannot tell.
    runtime_src = ROOT / "assets" / "dlss5-runtimes"
    if runtime_src.is_dir():
        runtimes_out = output / "runtimes"
        runtimes_out.mkdir(parents=True, exist_ok=True)
        for item in runtime_src.iterdir():
            if item.is_file():
                shutil.copy2(item, runtimes_out / item.name)
        default_runtime = wwmi_out / "reshade" / "nvngx_dlssnr.dll"
        if default_runtime.exists():
            default_runtime.unlink()

    sanitize_xxmi_config(xxmi_root / "XXMI Launcher Config.json", xxmi_out / "XXMI Launcher Config.json")

    dx12 = output / "dx12"
    dx12.mkdir(parents=True)
    reshade_dll = wwmi_src / "reshade" / "d3d12.dll"
    if reshade_dll.is_file():
        shutil.copy2(reshade_dll, dx12 / "dxgi.dll")
    dx12_source = find_dx12_source(win64)
    if dx12_source is not None:
        addon = dx12_source / "wwmi_dx12.addon64"
        if addon.is_file():
            shutil.copy2(addon, dx12 / "wwmi_dx12.addon64")
        runtime = dx12_source / "wwmi_dx12"
        if runtime.is_dir():
            shutil.copytree(runtime, dx12 / "wwmi_dx12")
        for name in ("ReShade.ini", "wwmi_dx12.ini"):
            source = dx12_source / name
            if source.is_file():
                shutil.copy2(source, dx12 / name)
    else:
        print("WARNING: no wwmi_dx12 source found; DX12 will be unavailable", file=sys.stderr)
    (dx12 / "ReShade.ini").write_text(
        "[GENERAL]\nPerformanceMode=0\n\n[ADDON]\nAddonPath=.\n\n[INPUT]\nKeyOverlay=36,0,0,0\n",
        encoding="utf-8",
    )

    # Overtone runtime for the portable build.  The launcher looks for
    # payload\overtone before %APPDATA%\Overtone\payload, so a clean machine
    # can switch to DX12 Overtone without Timbre installed.  The 0.3.1 zip
    # had this folder by hand; without it the app reports E044 on a new PC.
    overtone_src = (
        Path(overtone_payload)
        if overtone_payload
        else Path(os.environ.get("APPDATA", "")) / "Overtone" / "payload"
    )
    overtone_names = (
        "overtone-dxgi.dll",
        "overtone-d3d12.dll",
        "overtone-d3d12-runtime.dll",
        "overtone-start.dll",
        "overtone-elevated.exe",
        "dxcompiler.dll",
        "overtone.settings.json",
    )
    overtone_out = output / "overtone"
    indexed = (overtone_src / "changes.toml").is_file()
    if indexed:
        if overtone_zh:
            raise SystemExit("新版 Overtone 使用官方语言资源，不能混用旧版汉化包")
        version = stage_indexed_runtime(overtone_src, overtone_out, timbre_dir)
        print(f"overtone: verified runtime {version}", file=sys.stderr)
    elif overtone_src.is_dir():
        present = [name for name in overtone_names if (overtone_src / name).is_file()]
        if present:
            overtone_out.mkdir(parents=True, exist_ok=True)
            for name in present:
                shutil.copy2(overtone_src / name, overtone_out / name)
            missing = [name for name in overtone_names if name not in present]
            print(
                f"overtone: {len(present)}/{len(overtone_names)} files from {overtone_src}"
                + (f" (missing: {', '.join(missing)})" if missing else ""),
                file=sys.stderr,
            )
    else:
        print(
            f"overtone: source not found ({overtone_src}); "
            "the portable build will need Timbre for Overtone mode",
            file=sys.stderr,
        )
    # Native-shell baseline extras: payload.ini decides where Timbre fetches
    # missing payload pieces; kept.toml is the pinned release index so a
    # pinned/offline machine can still run native deploy_runtime.
    if not indexed and overtone_out.is_dir():
        baseline_assets = ROOT / "assets" / "overtone"
        appdata_overtone = Path(os.environ.get("APPDATA", "")) / "Overtone"
        for name, candidates in (
            ("kept.toml", (baseline_assets / "kept.toml", Path(os.environ.get("APPDATA", "")) / "com.timbre.app" / "releases" / "kept.toml")),
            ("payload.ini", (baseline_assets / "payload.ini", appdata_overtone / "payload.ini")),
        ):
            for candidate in candidates:
                if candidate.is_file():
                    shutil.copy2(candidate, overtone_out / name)
                    print(f"overtone: {name} from {candidate}", file=sys.stderr)
                    break

    # Older Overtone builds only showed Chinese through a fan patch zip; the
    # pinned 26.1223.0 official payload already carries its own zh-CN
    # translation table (Language=zh-CN).  A patch zip is applied only when one
    # matching OVERTONE_VERSION exists in overtone_汉化\.
    zh_zip = Path(overtone_zh) if overtone_zh else find_overtone_zh_zip(OVERTONE_VERSION)
    if not indexed and overtone_out.is_dir() and zh_zip is not None:
        info = stage_overtone_zh(overtone_out, zh_zip, OVERTONE_VERSION)
        print(
            f"overtone: zh-CN {info['version']} applied from {zh_zip.name} "
            f"({info['zh_keys']} strings, dxgi {info['dxgi_sha256'][:12]}…)",
            file=sys.stderr,
        )
    if not indexed and overtone_out.is_dir():
        try:
            verify_payload(overtone_out)
        except AppError as exc:
            raise SystemExit(
                f"overtone: 已暂存的 payload 不是锁定的 Overtone {OVERTONE_VERSION}"
                f"（{exc.detail or exc.message}）。\n"
                "用 --overtone-payload 指向对应版本的官方 payload 目录"
                "（含 overtone-dxgi.dll / overtone-d3d12.dll / overtone-start.dll / "
                "dxcompiler.dll / overtone.settings.json）。"
            ) from exc

    # Overtone DX12 DLSS5 NR (Lecram v15.6.67 / DLSS5 NR v11): one ReShade
    # add-on and two per-family runtimes.  The launcher picks the runtime by
    # GPU generation and chains ReShade as dxgi.reshade.dll in Overtone mode.
    dlss5_src = (
        Path(dlss5_nr_dir)
        if dlss5_nr_dir is not None
        else ROOT / "assets" / "dlss5-nr"
    )
    dlss5_names = (
        "dlss5-nr.addon64",
        "dlss5-nr.build.json",
        "nvngx_dlssnr_20-30-40.dll",
        "nvngx_dlssnr_50.dll",
        "renodx-mfgunlock.addon64",
    )
    if dlss5_src.is_dir():
        dlss5_out = output / "dlss5-nr"
        dlss5_out.mkdir(parents=True, exist_ok=True)
        staged: list[str] = []
        for name in dlss5_names:
            source = dlss5_src / name
            if source.is_file():
                shutil.copy2(source, dlss5_out / name)
                staged.append(name)
        missing_dlss5 = [name for name in dlss5_names if name not in staged]
        print(
            f"dlss5-nr: {len(staged)}/{len(dlss5_names)} files from {dlss5_src}"
            + (f" (missing: {', '.join(missing_dlss5)})" if missing_dlss5 else ""),
            file=sys.stderr,
        )
    else:
        print(
            f"WARNING: dlss5-nr source not found ({dlss5_src}); "
            "Overtone DLSS5 will be unavailable",
            file=sys.stderr,
        )

    # Timbre is the only thing that writes overtone.mod.toml for JASM/XXMI
    # mods.  Ship it beside the runtime so a clean PC gets one-click import
    # without a separate install or path setting.
    if timbre_dir is not None:
        timbre_src = Path(timbre_dir)
        timbre_exe = timbre_src / "timbre.exe"
        if timbre_exe.is_file():
            timbre_out = output / "timbre"
            timbre_out.mkdir(parents=True, exist_ok=True)
            for name in ("timbre.exe", "NOTICES.txt", "TERMS.txt"):
                source = timbre_src / name
                if source.is_file():
                    shutil.copy2(source, timbre_out / name)
            games = timbre_src / "games"
            if games.is_dir():
                copy_tree(games, timbre_out / "games", common_exclude, set())
            # Native shell: keep Timbre's official update source live.  The
            # launcher only checks for updates; installing one is a manual
            # button that calls Timbre's own installer.
            print(
                f"timbre: staged from {timbre_src} (updater live, manual shell update)",
                file=sys.stderr,
            )
        else:
            print(
                f"timbre: source not found ({timbre_src}); "
                "one-click import will be unavailable",
                file=sys.stderr,
            )

    files = []
    for path in sorted(output.rglob("*")):
        if path.is_file():
            files.append(
                {
                    "path": path.relative_to(output).as_posix(),
                    "sha256": sha256_file(path),
                    "size": path.stat().st_size,
                }
            )
    manifest = {
        "schema": 1,
        "version": datetime.now().strftime("%Y.%m.%d.%H%M"),
        "created": datetime.now().isoformat(timespec="seconds"),
        "files": files,
    }
    write_json(output / "manifest.json", manifest)
    return output


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--xxmi-root", type=Path, default=Path(r"F:\XXMI"))
    parser.add_argument("--win64", type=Path, default=None)
    parser.add_argument("--output", type=Path, default=ROOT / ".build" / "payload")
    parser.add_argument("--with-shaders", action="store_true")
    parser.add_argument(
        "--overtone-payload",
        type=Path,
        default=None,
        help=r"Overtone payload folder (default %APPDATA%\Overtone\payload)",
    )
    parser.add_argument(
        "--timbre-dir",
        type=Path,
        default=Path(r"F:\Timbre"),
        help="Timbre install folder staged into payload\\timbre (one-click import)",
    )
    parser.add_argument(
        "--overtone-zh",
        type=Path,
        default=None,
        help=(
            "zh-CN Overtone patch zip (default: newest matching "
            "overtone_汉化\\*简中*Overtone <version>*.zip)"
        ),
    )
    parser.add_argument(
        "--dlss5-nr-dir",
        type=Path,
        default=None,
        help="DLSS5 NR manual-install folder staged into payload/dlss5-nr",
    )
    args = parser.parse_args()
    if not (args.xxmi_root / "WWMI" / "d3dx.ini").is_file():
        raise SystemExit(f"not an XXMI root: {args.xxmi_root}")
    out = build_payload(
        args.xxmi_root,
        args.win64,
        args.output.resolve(),
        args.with_shaders,
        args.overtone_payload,
        args.timbre_dir,
        args.overtone_zh,
        args.dlss5_nr_dir,
    )
    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    print(f"payload: {out}")
    print(f"version: {manifest['version']}")
    print(f"files: {len(manifest['files'])}")
    print(f"bytes: {sum(item['size'] for item in manifest['files']):,}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
