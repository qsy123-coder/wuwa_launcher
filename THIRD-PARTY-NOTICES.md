# Third-Party Notices

This launcher orchestrates external runtimes. It does not bundle XXMI, WWMI, WWMI-DX12, or ReShade binaries.

## XXMI Launcher

- https://github.com/SpectrumQT/XXMI-Launcher
- License: GPL-3.0
- Used as the DX11 launch bridge and as the reference for game-path / WWMI detection.

## WWMI-Package

- https://github.com/SpectrumQT/WWMI-Package
- License: GPL-3.0
- The WWMI folder and `Mods` directory are managed by XXMI; this launcher reads their paths only.

## WWMI-DX12

- https://github.com/lekarsenten/wwmi-dx12
- GameBanana: https://gamebanana.com/tools/24450
- License: GPL-3.0
- Downloaded from GitHub Releases at deploy time; SHA-256 verified against the release asset digest.

## ReShade

- https://reshade.me
- ReShade is installed by the user (Full Add-on Support build, 6.8.0+). Its license terms are included with the ReShade distribution.

## Overtone / Timbre

- The portable package bundles the Overtone runtime under `payload\overtone` and
  Timbre under `payload\timbre`, with their own `NOTICES.txt` / `TERMS.txt`.
- Timbre performs the one-click intake that writes `overtone.mod.toml`; the
  launcher only starts it and waits for its log line.

## 7-Zip

- https://www.7-zip.org
- License: GNU LGPL (7z.dll also includes unRAR license restriction and BSD clauses); see `assets/7z/License.txt`.
- Bundled under `payload\7z` and used only to parse/extract dropped Mod packages (`zip` / `rar` / `7z` / self-extracting `exe`); dropped executables are never run.

## Python dependencies

- customtkinter (MIT)
- darkdetect (BSD-3-Clause)
- Pillow (HPND)
- psutil (BSD-3-Clause)
- requests (Apache-2.0)

## This project

GPL-3.0. See `LICENSE`.
