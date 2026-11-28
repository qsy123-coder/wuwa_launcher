"""Deploy / restore the ASI-loader chain into the game's Win64 folder.

Layout (same recipe as the reference bundle):

    Win64\\d3d11.dll            Ultimate-ASI-Loader (loads scripts\\*.asi at load time)
    Win64\\dxgi.dll             3DMigoto 1.3.16 DXGI proxy
    Win64\\scripts\\d3d11.asi  3DMigoto (copy of XXMI\\WWMI\\d3d11.dll)
    Win64\\scripts\\ReShade.asi ReShade (copy of ...\\reshade\\d3d12.dll)
    Win64\\scripts\\d3dx.ini, Mods\\, Core\\ ...   config + links to XXMI's tree

Both DLLs are loaded by the game's own loader before the device is created, so
the driver's frame generator cannot take the swap chain first.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import time
from pathlib import Path

BUNDLE = Path(r"F:\BaiduNetdiskDownload\MC-MOD整合包\鸣潮\对应dlss5所需文件\xxmi+reshade680+sm")
MANAGED = ("d3d11.dll", "dxgi.dll", "scripts")
JUNCTIONS = ("Mods", "Core", "ShaderFixes", "ShaderCache")


def _run(cmd: list[str]) -> None:
    subprocess.run(cmd, capture_output=True, text=True)


def _backup(win64: Path, backup: Path) -> list[str]:
    backup.mkdir(parents=True, exist_ok=True)
    moved: list[str] = []
    for name in MANAGED:
        source = win64 / name
        if not source.exists():
            continue
        target = backup / name
        if source.is_dir():
            shutil.copytree(source, target)
        else:
            shutil.copy2(source, target)
        moved.append(name)
    return moved


def _clear(win64: Path) -> None:
    for name in MANAGED:
        path = win64 / name
        if path.is_symlink() or path.is_file():
            path.unlink()
        elif path.is_dir():
            # rmtree does not follow junctions
            shutil.rmtree(path)


def deploy(win64: Path, wwmi: Path, bundle: Path = BUNDLE) -> dict[str, object]:
    stamp = time.strftime("%Y%m%d-%H%M%S")
    backup = win64.parents[3] / "wuwa-asi-backup" / stamp
    saved = _backup(win64, backup)
    _clear(win64)

    shutil.copy2(bundle / "d3d11.dll", win64 / "d3d11.dll")
    shutil.copy2(bundle / "dxgi.dll", win64 / "dxgi.dll")

    scripts = win64 / "scripts"
    scripts.mkdir()
    shutil.copy2(wwmi / "d3d11.dll", scripts / "d3d11.asi")
    for name in ("d3dx.ini", "d3dx_user.ini"):
        source = wwmi / name
        if source.is_file():
            shutil.copy2(source, scripts / name)
    for name in JUNCTIONS:
        source = wwmi / name
        if source.is_dir():
            _run(["cmd", "/c", "mklink", "/J", str(scripts / name), str(source)])

    reshade_src = wwmi / "reshade"
    shutil.copy2(reshade_src / "d3d12.dll", scripts / "ReShade.asi")
    for name in ("ReShade.ini", "renodx-dlss5.addon64", "ReshadeEffectShaderToggler.addon64"):
        source = reshade_src / name
        if source.is_file():
            shutil.copy2(source, scripts / name)
    nvngx = reshade_src / "nvngx_dlssnr.dll"
    if nvngx.is_file():
        # 165 MB: link instead of copying
        _run(["cmd", "/c", "mklink", "/H", str(scripts / "nvngx_dlssnr.dll"), str(nvngx)])
    return {
        "backup": str(backup),
        "saved": ",".join(saved),
        "scripts": sorted(p.name for p in scripts.iterdir()),
    }


def restore(win64: Path, backup: Path) -> list[str]:
    _clear(win64)
    restored: list[str] = []
    for name in MANAGED:
        source = backup / name
        if source.is_dir():
            shutil.copytree(source, win64 / name)
            restored.append(name)
        elif source.is_file():
            shutil.copy2(source, win64 / name)
            restored.append(name)
    return restored


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--game", default=r"F:\Wuthering Waves\Wuthering Waves Game")
    parser.add_argument("--wwmi", default=r"F:\XXMI\WWMI")
    parser.add_argument("--restore-backup", default="")
    args = parser.parse_args()
    win64 = Path(args.game) / "Client" / "Binaries" / "Win64"
    if args.restore_backup:
        print(json.dumps({"restored": restore(win64, Path(args.restore_backup))}))
        return 0
    print(json.dumps(deploy(win64, Path(args.wwmi)), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
