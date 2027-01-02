"""Run Timbre's native self-update without showing the Timbre manager.

Timbre's ``install_update`` downloads its NSIS installer, updates the installed
Timbre copy (``InstallLocation`` in the uninstall registry) and launches that
copy at the end.  The launcher only uses its bundled hidden Timbre, so the
visible manager window and the untouched bundled executable both need care:

* a global :class:`TimbreWindowGuard` hides every ``timbre.exe`` window while
  the installer runs, including the manager it launches;
* the newly installed executable is copied over the bundled backend (after
  stopping the updater-launched copy), so the next update check sees the new
  version instead of prompting forever;
* the hidden backend is then restarted from the updated bundled executable.
"""

from __future__ import annotations

import ctypes
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from ctypes import wintypes
from pathlib import Path

from . import startup_log


class _VS_FIXEDFILEINFO(ctypes.Structure):
    _fields_ = [
        ("dwSignature", wintypes.DWORD),
        ("dwStrucVersion", wintypes.DWORD),
        ("dwFileVersionMS", wintypes.DWORD),
        ("dwFileVersionLS", wintypes.DWORD),
        ("dwProductVersionMS", wintypes.DWORD),
        ("dwProductVersionLS", wintypes.DWORD),
        ("dwFileFlagsMask", wintypes.DWORD),
        ("dwFileFlags", wintypes.DWORD),
        ("dwFileOS", wintypes.DWORD),
        ("dwFileType", wintypes.DWORD),
        ("dwFileSubtype", wintypes.DWORD),
        ("dwFileDateMS", wintypes.DWORD),
        ("dwFileDateLS", wintypes.DWORD),
    ]


def read_file_version(path: Path | str) -> str:
    """Read the Windows PE file version (e.g. ``"26.1224.0.0"``), or ``""``."""
    target = Path(path)
    if os.name != "nt" or not target.is_file():
        return ""
    try:
        version = ctypes.WinDLL("version", use_last_error=True)
        version.GetFileVersionInfoSizeW.restype = wintypes.DWORD
        version.GetFileVersionInfoSizeW.argtypes = [
            wintypes.LPCWSTR,
            ctypes.POINTER(wintypes.DWORD),
        ]
        version.GetFileVersionInfoW.restype = wintypes.BOOL
        version.GetFileVersionInfoW.argtypes = [
            wintypes.LPCWSTR,
            wintypes.DWORD,
            wintypes.DWORD,
            ctypes.c_void_p,
        ]
        version.VerQueryValueW.restype = wintypes.BOOL
        version.VerQueryValueW.argtypes = [
            ctypes.c_void_p,
            wintypes.LPCWSTR,
            ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(wintypes.UINT),
        ]
        size = int(version.GetFileVersionInfoSizeW(str(target), None))
        if size <= 0:
            return ""
        buffer = ctypes.create_string_buffer(size)
        if not version.GetFileVersionInfoW(str(target), 0, size, buffer):
            return ""
        pointer = ctypes.c_void_p()
        length = wintypes.UINT()
        if not version.VerQueryValueW(
            buffer, "\\", ctypes.byref(pointer), ctypes.byref(length)
        ):
            return ""
        if length.value < ctypes.sizeof(_VS_FIXEDFILEINFO):
            return ""
        info = ctypes.cast(
            pointer, ctypes.POINTER(_VS_FIXEDFILEINFO)
        ).contents
        if int(info.dwSignature) != 0xFEEF04BD:
            return ""
        ms = int(info.dwFileVersionMS)
        ls = int(info.dwFileVersionLS)
        return f"{ms >> 16}.{ms & 0xFFFF}.{ls >> 16}.{ls & 0xFFFF}"
    except Exception:
        return ""


def display_version(path: Path | str) -> str:
    raw = read_file_version(path)
    if not raw:
        return ""
    parts = raw.split(".")
    while len(parts) > 3 and parts[-1] == "0":
        parts.pop()
    return ".".join(parts)


def version_tuple(text: str | None) -> tuple[int, ...]:
    parts: list[int] = []
    for piece in str(text or "").strip().split("."):
        try:
            parts.append(int(piece))
        except ValueError:
            break
    while len(parts) > 1 and parts[-1] == 0:
        parts.pop()
    return tuple(parts)


def is_newer(candidate: str | None, current: str | None) -> bool:
    cand = version_tuple(candidate)
    cur = version_tuple(current)
    if not cand:
        return False
    if not cur:
        return True
    width = max(len(cand), len(cur))
    cand += (0,) * (width - len(cand))
    cur += (0,) * (width - len(cur))
    return cand > cur


def _norm(path: Path | str) -> str:
    try:
        return os.path.normcase(str(Path(path).resolve()))
    except OSError:
        return os.path.normcase(str(path))


def same_path(left: Path | str, right: Path | str) -> bool:
    return _norm(left) == _norm(right)


def _registry_install_dirs() -> list[Path]:
    if os.name != "nt":
        return []
    try:
        import winreg
    except Exception:
        return []
    roots = [
        (winreg.HKEY_CURRENT_USER, winreg.KEY_WOW64_64KEY),
        (winreg.HKEY_CURRENT_USER, winreg.KEY_WOW64_32KEY),
        (winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_64KEY),
        (winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_32KEY),
    ]
    uninstall = r"Software\Microsoft\Windows\CurrentVersion\Uninstall"
    found: list[Path] = []
    seen: set[str] = set()
    for hive, view in roots:
        try:
            root = winreg.OpenKey(hive, uninstall, 0, winreg.KEY_READ | view)
        except OSError:
            continue
        with root:
            index = 0
            while True:
                try:
                    name = winreg.EnumKey(root, index)
                    index += 1
                except OSError:
                    break
                try:
                    with winreg.OpenKey(root, name) as key:
                        display = _reg_value(key, "DisplayName")
                        if "timbre" not in display.lower():
                            continue
                        location = _reg_value(key, "InstallLocation")
                        if not location:
                            uninstaller = _reg_value(key, "UninstallString")
                            if uninstaller:
                                location = str(Path(uninstaller.strip('"')).parent)
                        location = location.strip().strip('"')
                        if not location:
                            continue
                        key_norm = os.path.normcase(location)
                        if key_norm in seen:
                            continue
                        seen.add(key_norm)
                        found.append(Path(location))
                except OSError:
                    continue
    return found


def _reg_value(key, name: str) -> str:
    import winreg

    try:
        value, _kind = winreg.QueryValueEx(key, name)
    except OSError:
        return ""
    return str(value or "")


def install_dirs_from_registry() -> list[Path]:
    """Installed Timbre directories recorded by the official installer."""
    return _registry_install_dirs()


def timbre_processes() -> list[tuple[int, str]]:
    """Running ``timbre.exe`` processes as ``(pid, executable path)``."""
    result: list[tuple[int, str]] = []
    try:
        import psutil

        for proc in psutil.process_iter(["pid", "name", "exe"]):
            try:
                if str(proc.info.get("name") or "").lower() != "timbre.exe":
                    continue
                result.append(
                    (
                        int(proc.info["pid"]),
                        str(proc.info.get("exe") or ""),
                    )
                )
            except (psutil.Error, OSError):
                continue
    except Exception:
        pass
    return result


def installer_processes() -> list[tuple[int, str]]:
    """Running Timbre NSIS setup processes (``Timbre_*_setup.exe``)."""
    result: list[tuple[int, str]] = []
    try:
        import psutil

        for proc in psutil.process_iter(["pid", "name", "exe"]):
            try:
                name = str(proc.info.get("name") or "").lower()
                exe = str(proc.info.get("exe") or "")
                low_exe = exe.lower().replace("/", "\\")
                if "timbre" in name and "setup" in name:
                    result.append((int(proc.info["pid"]), exe))
                elif (
                    "timbre" in low_exe
                    and "setup" in low_exe
                    and low_exe.endswith(".exe")
                ):
                    result.append((int(proc.info["pid"]), exe))
            except (psutil.Error, OSError):
                continue
    except Exception:
        pass
    return result


def wait_for_installer_exit(timeout: float = 30.0) -> bool:
    """Wait until the updater's setup process has finished."""
    deadline = time.monotonic() + max(0.5, float(timeout))
    while time.monotonic() < deadline:
        if not installer_processes():
            return True
        time.sleep(0.2)
    return False


def _installed_candidates() -> list[Path]:
    candidates: list[Path] = []
    seen: set[str] = set()
    for directory in list(install_dirs_from_registry()):
        exe = Path(directory) / "timbre.exe"
        key = _norm(exe)
        if key not in seen:
            seen.add(key)
            candidates.append(exe)
    for _pid, exe in timbre_processes():
        if not exe:
            continue
        path = Path(exe)
        key = _norm(path)
        if key not in seen:
            seen.add(key)
            candidates.append(path)
    return candidates


def wait_for_installed_timbre(
    target_exe: Path | str,
    current_version: str,
    before_pids: set[int] | None = None,
    *,
    timeout: float = 90.0,
    poll_interval: float = 0.25,
    observed: list[Path] | None = None,
) -> Path | None:
    """Wait for the installer to finish and return the newer executable path.

    The updater's NSIS installer launches the installed copy when it finishes,
    so a new ``timbre.exe`` process (or a changed version of the target exe)
    means installation is complete.  A registry-installed executable whose
    version changed during this update is a slower fallback.  An already newer
    installed copy that existed *before* the update is ignored as a completion
    signal (the installer would only be reinstalling the same version).
    """
    target = Path(target_exe)
    before = set(before_pids or set())
    before_candidates = {
        _norm(path): read_file_version(path) for path in _installed_candidates()
    }
    stable_since: dict[str, float] = {}
    deadline = time.monotonic() + max(1.0, float(timeout))
    while time.monotonic() < deadline:
        for seen in list(observed or []):
            if is_newer(read_file_version(seen), current_version):
                return Path(seen)
        # A new timbre.exe process is the installer finishing and launching
        # the installed copy.  Its path may equal the target (the launcher's
        # dev copy and the installed copy can be the same file).
        for pid, exe in timbre_processes():
            if pid in before or not exe:
                continue
            path = Path(exe)
            if is_newer(read_file_version(path), current_version):
                return path
        installer_running = bool(installer_processes())
        if not installer_running:
            if is_newer(read_file_version(target), current_version):
                return target
            for path in _installed_candidates():
                if same_path(path, target):
                    continue
                key = _norm(path)
                version = read_file_version(path)
                if not is_newer(version, current_version):
                    stable_since.pop(key, None)
                    continue
                # Only a candidate that appeared or changed during this
                # update is evidence the installer finished; a previously
                # newer installed copy may already exist before the installer
                # runs.
                if key in before_candidates and before_candidates[key] == version:
                    continue
                first = stable_since.get(key)
                now = time.monotonic()
                if first is None:
                    stable_since[key] = now
                elif now - first >= 1.5:
                    return path
        else:
            stable_since.clear()
        time.sleep(max(0.05, float(poll_interval)))
    return None


def kill_timbre_processes(
    *, keep_pids: set[int] | None = None, only_path: Path | str | None = None
) -> int:
    """Stop running ``timbre.exe`` processes except *keep_pids*."""
    keep = set(keep_pids or set())
    only_norm = _norm(only_path) if only_path else ""
    killed = 0
    try:
        import psutil
    except Exception:
        return 0
    targets = []
    for proc in psutil.process_iter(["pid", "name", "exe"]):
        try:
            if str(proc.info.get("name") or "").lower() != "timbre.exe":
                continue
            pid = int(proc.info["pid"])
            if pid in keep or pid == os.getpid():
                continue
            exe = str(proc.info.get("exe") or "")
            if only_norm and (not exe or _norm(exe) != only_norm):
                continue
            targets.append(proc)
        except (psutil.Error, OSError):
            continue
    for proc in targets:
        try:
            proc.terminate()
        except Exception:
            pass
    try:
        _gone, alive = psutil.wait_procs(targets, timeout=2.0)
    except Exception:
        alive = targets
    for proc in alive:
        try:
            proc.kill()
        except Exception:
            pass
    killed = len(targets)
    return killed


def replace_executable(source: Path | str, target: Path | str) -> None:
    """Atomically copy *source* over *target*, retrying briefly while unlocked."""
    src = Path(source)
    dst = Path(target)
    dst.parent.mkdir(parents=True, exist_ok=True)
    temp = dst.with_name(f".{dst.name}.{os.getpid()}.new")
    last_error: Exception | None = None
    try:
        shutil.copy2(src, temp)
        for attempt in range(40):
            try:
                os.replace(temp, dst)
                return
            except PermissionError as exc:
                last_error = exc
                time.sleep(0.25)
        raise last_error or PermissionError(f"无法替换 {dst}")
    finally:
        try:
            if temp.exists():
                temp.unlink()
        except OSError:
            pass


def install_update_silently(service, *, timeout: float = 90.0) -> object:
    """Call native ``install_update`` without leaving a visible Timbre window.

    Returns the native installer result.  The bundled Timbre executable is
    replaced with the freshly installed version and the hidden backend is
    restarted from it before returning.
    """
    from .timbre_window import TimbreWindowGuard

    client = service.client
    target = Path(client.timbre_exe)
    current_version = read_file_version(target)
    before_pids = {pid for pid, _exe in timbre_processes()}
    guard = TimbreWindowGuard.all_timbre(
        max_seconds=max(180.0, float(timeout) + 90.0),
        exclude_pids=before_pids,
    ).start()
    observed: list[Path] = []
    observed_lock = threading.Lock()
    watch_stop = threading.Event()

    def watch_new_timbre() -> None:
        """Kill the manager the installer launches as soon as it appears."""
        try:
            import psutil
        except Exception:
            return
        while not watch_stop.is_set():
            for pid, exe in timbre_processes():
                if pid in before_pids or not exe:
                    continue
                path = Path(exe)
                if is_newer(read_file_version(path), current_version):
                    with observed_lock:
                        if not any(same_path(path, item) for item in observed):
                            observed.append(path)
                try:
                    psutil.Process(pid).kill()
                except Exception:
                    pass
            watch_stop.wait(0.01)

    watcher = threading.Thread(
        target=watch_new_timbre, name="timbre-update-watcher", daemon=True
    )
    watcher.start()
    try:
        service.provision()
        startup_log.log(
            f"timbre-update: 开始原生更新 current={current_version or '?'} "
            f"target={target}"
        )
        result = service.install_update()
        startup_log.log("timbre-update: 原生安装器完成，等待新版 Timbre ...")
        with observed_lock:
            seen_now = list(observed)
        source = wait_for_installed_timbre(
            target,
            current_version,
            before_pids,
            timeout=timeout,
            observed=seen_now,
        )
        if not wait_for_installer_exit(timeout=30.0):
            startup_log.log(
                "timbre-update: 安装器仍在运行，继续隐藏 Timbre 窗口并收尾",
                "WARNING",
            )
    except BaseException:
        guard.stop()
        raise
    finally:
        watch_stop.set()
        watcher.join(timeout=1.0)
    try:
        try:
            client.stand_down()
        except Exception:
            try:
                client.close()
            except Exception:
                pass
        kill_timbre_processes(keep_pids=before_pids)
        time.sleep(0.25)
        if source is None:
            startup_log.log(
                "timbre-update: 未发现更新后的 Timbre 可执行文件，保留现有后端文件",
                "WARNING",
            )
        else:
            new_version = read_file_version(source)
            if not same_path(source, target):
                replace_executable(source, target)
                startup_log.log(
                    f"timbre-update: 已同步新版 Timbre {new_version} "
                    f"{source} -> {target}"
                )
            else:
                startup_log.log(
                    f"timbre-update: Timbre 已原地更新到 {new_version}"
                )
        kill_timbre_processes(keep_pids=before_pids)
        last_error: Exception | None = None
        for attempt in range(3):
            try:
                client.restart()
                last_error = None
                break
            except Exception as exc:
                last_error = exc
                startup_log.log(
                    f"timbre-update: 重启隐藏 Timbre 第 {attempt + 1} 次失败: {exc}",
                    "WARNING",
                )
                kill_timbre_processes(keep_pids=before_pids)
                time.sleep(0.8)
        if last_error is not None:
            startup_log.log(
                f"timbre-update: 自动重启隐藏 Timbre 失败，将在下次调用时重试: {last_error}",
                "WARNING",
            )
        else:
            hidden_pid = getattr(getattr(client, "_proc", None), "pid", None)
            keep = {int(hidden_pid)} if hidden_pid else set()
            kill_timbre_processes(
                keep_pids=keep | before_pids
            )
            startup_log.log(
                "timbre-update: 隐藏 Timbre 已自动重启 "
                f"pid={hidden_pid or '?'} version="
                f"{read_file_version(target) or '?'}"
            )
        # Keep the global guard up briefly after the restart / installer exit.
        time.sleep(2.0)
        return result
    finally:
        guard.stop()


def install_portable_backend(source: Path, target: Path) -> None:
    """Commit only the extracted, verified package and its own manifest entry."""
    from .payload import sha256_file

    manifest = target.parent.parent / "manifest.json"
    if not manifest.is_file():
        if target.parent.parent.name.lower() == "payload":
            raise RuntimeError("缺少便携包清单，请重新解压完整包")
        replace_executable(source, target)
        return
    original = manifest.read_bytes()
    data = json.loads(original.decode("utf-8-sig"))
    entries = [
        row for row in data["files"]
        if str(row.get("path", "")).replace("\\", "/").lower() == "timbre/timbre.exe"
    ]
    if len(entries) != 1 or target.parent.name.lower() != "timbre" or target.name.lower() != "timbre.exe":
        raise RuntimeError("便携包模组组件清单异常，请重新解压完整包")
    entry = entries[0]
    entry.update(size=source.stat().st_size, sha256=sha256_file(source))
    # Keep the backup on the same volume so rollback is an atomic rename.
    with tempfile.TemporaryDirectory(dir=manifest.parent, prefix=".component-") as tmp:
        backup = Path(tmp) / "previous.exe"
        staged = Path(tmp) / "manifest.json"
        staged.write_text(json.dumps(data, ensure_ascii=False, indent=4), encoding="utf-8")
        shutil.copy2(target, backup)
        if manifest.read_bytes() != original:
            raise RuntimeError("更新期间便携包清单已变化，请重试")
        replace_executable(source, target)
        try:
            if sha256_file(target) != entry["sha256"]:
                raise RuntimeError("模组组件写入校验失败")
            os.replace(staged, manifest)
        except Exception:
            os.replace(backup, target)
            raise


def install_update_from_index(
    service,
    index_text: str,
    *,
    route=None,
    timeout: float = 900.0,
    progress=None,
) -> dict[str, object]:
    """Update Timbre and the Overtone runtime from the official mirror CDN.

    * Timbre: downloads the x64 setup from ``dl.tonewright.dev``, verifies its
      SHA-256, unpacks ``timbre.exe`` with the bundled 7-Zip and atomically
      replaces the launcher's Timbre executable.
    * Overtone: downloads every runtime file whose local SHA-256 differs from
      the official index (dxgi/d3d12/start/settings/etc.), verifies SHA-256
      and writes it into ``%APPDATA%/Overtone/payload`` (old files backed up).
    * Updates the local release index (kept.toml) and restarts the hidden
      backend.
    * ``progress(done_bytes, total_bytes, message)`` reports real download
      progress for the UI progress bar.
    """
    from . import archive_extract, update_network

    def _emit(done: int, total: int, message: str) -> None:
        if progress is None:
            return
        try:
            progress(int(done), int(total), str(message))
        except Exception:
            pass

    def _mb(value: int) -> str:
        return f"{value / (1024 * 1024):.1f} MB"

    if not re.match(r"^[0-9a-fA-F]{128}\n", index_text):
        raise ValueError("更新需要带官方签名的组件发布索引")
    latest_map = update_network.parse_latest_products(index_text)
    latest_timbre = latest_map.get("timbre") or ""
    latest_runtime = latest_map.get("runtime") or ""
    installer = update_network.find_timbre_installer(index_text)
    runtime_release = update_network.find_runtime_release(index_text)
    seven = archive_extract.find_7z()

    client = service.client
    target = Path(client.timbre_exe)
    current_timbre = read_file_version(target)
    appdata = os.environ.get("APPDATA") or str(
        Path.home() / "AppData" / "Roaming"
    )
    runtime_dir = Path(appdata) / "Overtone" / "payload"
    current_runtime = ""
    fingerprints: dict[str, str] = {}
    for runtime_name in update_network.RUNTIME_VERSION_FILES:
        runtime_file = runtime_dir / runtime_name
        if runtime_file.is_file():
            try:
                fingerprints[runtime_name] = update_network.sha256_file(
                    runtime_file
                )
            except OSError:
                pass
    if fingerprints:
        current_runtime = update_network.identify_runtime_version_from_files(
            index_text, fingerprints
        )
    if not current_runtime:
        current_runtime = update_network.read_runtime_changes_version(
            runtime_dir / "changes.toml"
        )

    timbre_needs = bool(
        installer
        and is_newer(str(installer.get("version") or latest_timbre), current_timbre)
    )
    if is_newer(latest_timbre, current_timbre) and not timbre_needs:
        raise RuntimeError("模组组件更新包缺失，请稍后重试")
    if timbre_needs and seven is None:
        raise RuntimeError("找不到内置 7-Zip，无法解包更新")

    pending_runtime: list[dict] = []
    local_runtime_files: list[tuple[dict, Path]] = []
    win64 = None
    try:
        config = Path(appdata) / "com.timbre.app/games/wuwa/config.json"
        folder = json.loads(config.read_text("utf-8-sig")).get("game_folder")
        if folder:
            win64 = Path(folder) / "Client/Binaries/Win64"
    except (OSError, ValueError, AttributeError):
        pass
    bundle = target.parent.parent / "overtone"
    if runtime_release and runtime_release.get("files"):
        modern = is_newer(latest_runtime, "26.1224.0") and any(
            f.get("name") == "overtone-d3d12-runtime.dll" for f in runtime_release["files"]
        )
        for entry in runtime_release["files"]:
            name = str(entry.get("name") or "")
            # Match the launcher's D3D12 repair plan. Keep the legacy host
            # for existing DXGI installations which may still need it.
            if modern and name == "overtone-dxgi.dll" and not (
                win64 and (win64 / "dxgi.dll").is_file()
            ):
                continue
            if not name:
                continue
            dest = runtime_dir / name
            expected = str(entry.get("sha256") or "").lower()
            if dest.is_file() and expected:
                try:
                    if update_network.sha256_file(dest) == expected:
                        continue
                except OSError:
                    pass
            local = update_network.runtime_candidate(name, expected, win64, bundle)
            if local is not None:
                local_runtime_files.append((entry, local))
                continue
            pending_runtime.append(entry)

    if not timbre_needs and not pending_runtime and not local_runtime_files:
        startup_log.log(
            f"timbre-update: Timbre {current_timbre or '?'} / "
            f"Overtone {current_runtime or '?'} 均已是官方最新"
        )
        _emit(0, 0, "Overtone 组件已是最新版本")
        return {
            "ok": True,
            "up_to_date": True,
            "version": latest_timbre or current_timbre,
            "timbre_version": current_timbre,
            "runtime_version": current_runtime,
            "source": "mirror",
        }

    setup_size = (
        int(installer.get("size") or 0)
        if timbre_needs and installer is not None
        else 0
    )
    runtime_total = sum(int(entry.get("size") or 0) for entry in pending_runtime)
    total_bytes = setup_size + runtime_total
    done_bytes = 0
    _emit(0, total_bytes, f"正在准备更新 0.0 / {_mb(total_bytes)}")

    work = Path(tempfile.mkdtemp(prefix="wuwa-timbre-update-"))
    try:
        source: Path | None = None
        if timbre_needs and installer is not None:
            if not re.fullmatch(r"[0-9a-fA-F]{64}", str(installer.get("sha256", ""))):
                raise RuntimeError("模组组件缺少更新校验值")
            setup = work / Path(str(installer["name"])).name
            startup_log.log(
                f"timbre-update: 从官方镜像下载 {installer['name']} "
                f"({installer.get('size') or 0} bytes)"
            )

            def setup_progress(received: int, _total: int) -> None:
                overall = done_bytes + int(received)
                _emit(
                    min(overall, total_bytes),
                    total_bytes,
                    f"正在下载模组组件 {_mb(overall)} / {_mb(total_bytes)}",
                )

            via = update_network.download_file(
                str(installer["url"]),
                setup,
                sha256=str(installer.get("sha256") or ""),
                size=int(installer.get("size") or 0),
                route=route,
                timeout=timeout,
                progress=setup_progress,
            )
            done_bytes += int(installer.get("size") or 0)
            _emit(done_bytes, total_bytes, f"模组组件下载完成")
            startup_log.log(f"timbre-update: 下载完成 {via}")
            extract_dir = work / "extract"
            extract_dir.mkdir(parents=True, exist_ok=True)
            proc = subprocess.run(
                [str(seven), "x", "-y", f"-o{extract_dir}", str(setup)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                timeout=120,
            )
            if proc.returncode != 0:
                raise RuntimeError(f"7-Zip 解包失败 rc={proc.returncode}")
            source = extract_dir / "timbre.exe"
            new_version = read_file_version(source)
            if not source.is_file() or not new_version:
                raise RuntimeError("安装包中没有有效的模组组件")
            if latest_timbre and version_tuple(new_version) != version_tuple(latest_timbre):
                raise RuntimeError("模组组件版本与发布索引不一致")
            if not is_newer(new_version, current_timbre):
                raise RuntimeError(
                    f"安装包版本 {new_version} 不比当前 {current_timbre or '?'} 新"
                )
        else:
            startup_log.log(
                f"timbre-update: Timbre 已是官方最新 {current_timbre or '?'}，跳过下载"
            )

        runtime_updates: list[tuple[dict, Path]] = []
        for entry, local in local_runtime_files:
            # Stage a snapshot before the backend can move its deployed files.
            name = str(entry["name"])
            copy = work / "reused" / name
            copy.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(local, copy)
            if update_network.sha256_file(copy) != str(entry["sha256"]).lower():
                raise RuntimeError(f"本机组件已改变，请重试：{name}")
            runtime_updates.append((entry, copy))
            startup_log.log(f"timbre-update: 复用本地文件 {name} <- {local}")
        if pending_runtime:
            runtime_stage = work / "runtime"
            runtime_stage.mkdir(parents=True, exist_ok=True)
            for index, entry in enumerate(pending_runtime):
                name = str(entry.get("name") or "")
                staged = runtime_stage / name
                size = int(entry.get("size") or 0)
                startup_log.log(
                    f"timbre-update: 下载 Overtone 运行时 {name} ({size} bytes)"
                )
                base = done_bytes

                def runtime_progress(
                    received: int,
                    _total: int,
                    _name: str = name,
                    _base: int = base,
                    _index: int = index,
                ) -> None:
                    overall = _base + int(received)
                    _emit(
                        min(overall, total_bytes),
                        total_bytes,
                        f"正在下载 Overtone 运行时 ({_index + 1}/{len(pending_runtime)}) "
                        f"{_name} {_mb(overall)} / {_mb(total_bytes)}",
                    )

                via = update_network.download_file(
                    str(entry["url"]),
                    staged,
                    sha256=str(entry.get("sha256") or "").lower(),
                    size=size,
                    route=route,
                    timeout=timeout,
                    progress=runtime_progress,
                )
                done_bytes += size
                _emit(
                    min(done_bytes, total_bytes),
                    total_bytes,
                    f"Overtone 运行时 {name} 下载完成",
                )
                startup_log.log(f"timbre-update: {name} 下载完成 {via}")
                runtime_updates.append((entry, staged))
            startup_log.log(
                f"timbre-update: Overtone 运行时待更新 {len(runtime_updates)} 个文件"
            )
        else:
            if not runtime_release or not runtime_release.get("files"):
                startup_log.log(
                    "timbre-update: 官方索引缺少 runtime 文件清单，跳过 Overtone 运行时",
                    "WARNING",
                )
            else:
                startup_log.log(
                    f"timbre-update: Overtone 运行时已是官方最新 "
                    f"{current_runtime or '?'}，无需下载"
                )

        _emit(total_bytes, total_bytes, "正在安装更新并重启后台 ...")
        try:
            client.stand_down()
        except Exception:
            try:
                client.close()
            except Exception:
                pass
        kill_timbre_processes(only_path=target)
        time.sleep(0.25)

        if source is not None:
            install_portable_backend(source, target)
            startup_log.log(
                f"timbre-update: 已通过官方镜像更新 Timbre "
                f"{current_timbre or '?'} -> {read_file_version(target)}"
            )

        if runtime_updates:
            runtime_dir.mkdir(parents=True, exist_ok=True)
            existing = [
                entry.get("name")
                for entry, _temp in runtime_updates
                if (runtime_dir / str(entry.get("name"))).is_file()
            ]
            if existing:
                stamp = time.strftime("%Y%m%d-%H%M%S")
                backup_dir = (
                    Path(appdata)
                    / "Overtone"
                    / f"payload-backup-{current_runtime or 'old'}-{stamp}"
                )
                backup_dir.mkdir(parents=True, exist_ok=True)
                for name in existing:
                    try:
                        shutil.copy2(
                            runtime_dir / str(name), backup_dir / str(name)
                        )
                    except OSError:
                        pass
                startup_log.log(
                    "timbre-update: 已备份旧 Overtone 运行时 "
                    f"{len(existing)} 个文件 -> {backup_dir}"
                )
            for entry, staged in runtime_updates:
                name = str(entry.get("name"))
                dest = runtime_dir / name
                temp = dest.with_name(f".{name}.{os.getpid()}.new")
                try:
                    shutil.copy2(staged, temp)
                    os.replace(temp, dest)
                finally:
                    try:
                        if temp.exists():
                            temp.unlink()
                    except OSError:
                        pass
            startup_log.log(
                f"timbre-update: 已更新 Overtone 运行时 "
                f"{current_runtime or '?'} -> {latest_runtime or '?'}"
            )

        kept_target = (
            Path(appdata) / "com.timbre.app" / "releases" / "kept.toml"
        )
        try:
            kept_target.parent.mkdir(parents=True, exist_ok=True)
            temp_kept = kept_target.with_name(
                f".{kept_target.name}.{os.getpid()}.tmp"
            )
            # Text mode on Windows rewrites LF as CRLF, invalidating the
            # detached signature Timbre needs when the network is unavailable.
            temp_kept.write_bytes(index_text.encode("utf-8"))
            os.replace(temp_kept, kept_target)
            startup_log.log("timbre-update: 已同步本地发布索引 kept.toml")
        except OSError as exc:
            startup_log.log(
                f"timbre-update: 写入 kept.toml 失败: {exc}", "WARNING"
            )

        kill_timbre_processes(only_path=target)
        last_error: Exception | None = None
        for attempt in range(3):
            try:
                client.restart()
                last_error = None
                break
            except Exception as exc:
                last_error = exc
                startup_log.log(
                    f"timbre-update: 重启隐藏 Timbre 第 {attempt + 1} 次失败: {exc}",
                    "WARNING",
                )
                kill_timbre_processes(only_path=target)
                time.sleep(0.8)
        if last_error is not None:
            startup_log.log(
                f"timbre-update: 自动重启隐藏 Timbre 失败，将在下次调用时重试: {last_error}",
                "WARNING",
            )
        else:
            hidden_pid = getattr(getattr(client, "_proc", None), "pid", None)
            keep = {int(hidden_pid)} if hidden_pid else set()
            kill_timbre_processes(keep_pids=keep, only_path=target)
            startup_log.log(
                "timbre-update: 隐藏 Timbre 已自动重启 "
                f"pid={hidden_pid or '?'} version="
                f"{read_file_version(target) or '?'}"
            )
        return {
            "ok": True,
            "version": latest_timbre or latest_runtime,
            "timbre_version": read_file_version(target),
            "runtime_version": latest_runtime or current_runtime,
            "timbre_updated": source is not None,
            "runtime_updated": [
                str(entry.get("name")) for entry, _temp in runtime_updates
            ],
            "source": "mirror",
        }
    finally:
        shutil.rmtree(work, ignore_errors=True)
