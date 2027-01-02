"""Hidden Timbre native backend client (Phase 1 of the native-shell refactor).

The launcher no longer reimplements Timbre's runtime deployment, tier choice,
game launch, Mod intake or profile handling.  Instead it starts the bundled
``timbre.exe`` hidden with a loopback WebView2 DevTools port and calls Timbre's
own Tauri commands through ``window.__TAURI_INTERNALS__.invoke``.

This module owns the transport:

* baseline seeding (bundled ``payload\\overtone`` + release index ``kept.toml``
  copied only when ``%APPDATA%`` is missing or older, never downgrading a
  native update);
* ``auto_update = false`` in Timbre's global config (check only, manual update);
* starting / hiding / stopping ``timbre.exe``;
* a serialized ``invoke(command, args)`` returning the command value or raising
  :class:`TimbreCommandError` with Timbre's own ``kind``/``message``.

Semantic wrappers (deploy, play, tiers, Mod library, updates) live in
``timbre_service.py``.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

from . import startup_log
from . import timbre_cdp

GAME_ID = "wuwa"
GAME_HEADER = timbre_cdp.GAME_HEADER

# Keep the version marker last. Modern Timbre moves DLLs on deploy and
# changes.toml is then the remaining record of the installed version.
BASELINE_PAYLOAD_FILES = (
    "overtone-dxgi.dll",
    "overtone-d3d12.dll",
    "overtone-start.dll",
    "dxcompiler.dll",
    "overtone.settings.json",
    "overtone-d3d12-runtime.dll",
    "overtone-elevated.exe",
    "dxilconv.dll",
    "d3d10warp.dll",
    "NOTICES.txt",
    "TERMS.txt",
    "changes.toml",
)


class TimbreError(RuntimeError):
    """Base error for the native Timbre bridge."""


class TimbreCommandError(TimbreError):
    """A command failed inside Timbre (or its arguments did not match)."""

    def __init__(
        self,
        command: str,
        kind: str,
        message: str,
        *,
        retry_in_ms: int | None = None,
        raw: str = "",
    ) -> None:
        self.command = command
        self.kind = kind
        self.message = message
        self.retry_in_ms = retry_in_ms
        self.raw = raw
        super().__init__(f"{command}: [{kind}] {message}")

    def to_dict(self) -> dict[str, object]:
        return {
            "command": self.command,
            "kind": self.kind,
            "message": self.message,
            "retry_in_ms": self.retry_in_ms,
        }


class TimbreUnavailable(TimbreError):
    """Timbre could not be started or the DevTools connection was lost."""


class _RemoteProcess:
    """Minimal Popen-like handle for a Timbre started by the medium host."""

    def __init__(self, pid: int, helper_pid: int = 0) -> None:
        self.pid = int(pid)
        self.helper_pid = int(helper_pid or 0)

    def poll(self) -> int | None:
        if self.pid <= 0:
            return 1
        try:
            import psutil

            proc = psutil.Process(self.pid)
            if proc.is_running() and proc.status() != psutil.STATUS_ZOMBIE:
                return None
            return 1
        except Exception:
            return 1

    def terminate(self) -> None:
        try:
            import psutil
        except Exception:
            return
        for pid in (self.pid, self.helper_pid):
            if pid and pid > 0:
                try:
                    psutil.Process(pid).terminate()
                except Exception:
                    pass

    def kill(self) -> None:
        self.terminate()

    def wait(self, timeout: float | None = None) -> int:
        import time

        deadline = time.monotonic() + float(timeout if timeout is not None else 5.0)
        while self.poll() is None:
            if time.monotonic() >= deadline:
                raise subprocess.TimeoutExpired("timbre", timeout)
            time.sleep(0.1)
        return 0


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temp.write_text(text, encoding="utf-8")
    os.replace(temp, path)


def _release_sequence(kept_path: Path) -> int | None:
    """The ``sequence = N`` in a Timbre release index, or ``None``."""
    try:
        head = kept_path.read_text(encoding="utf-8", errors="replace")[:4096]
    except OSError:
        return None
    for line in head.splitlines():
        stripped = line.strip()
        if stripped.startswith("sequence"):
            _key, sep, value = stripped.partition("=")
            if sep:
                try:
                    return int(value.strip().strip('"'))
                except ValueError:
                    return None
    return None


def parse_timbre_error(command: str, raw: str) -> TimbreCommandError:
    """Turn Timbre's JS thrown error into a :class:`TimbreCommandError`."""
    text = raw.strip()
    if text.startswith('"') and text.endswith('"'):
        try:
            text = json.loads(text)
        except ValueError:
            pass
    if text.startswith("{"):
        try:
            data = json.loads(text)
        except ValueError:
            data = None
        if isinstance(data, dict) and "kind" in data and "message" in data:
            retry = data.get("retry_in_ms")
            return TimbreCommandError(
                command,
                str(data.get("kind") or "Error"),
                str(data.get("message") or ""),
                retry_in_ms=int(retry) if isinstance(retry, int) else None,
                raw=raw,
            )
    if "missing required key" in text or "invalid args" in text:
        return TimbreCommandError(command, "InvalidArgs", text, raw=raw)
    if text.startswith("Command ") and text.endswith(" not found"):
        return TimbreCommandError(command, "UnknownCommand", text, raw=raw)
    return TimbreCommandError(command, "Failed", text or "unknown error", raw=raw)


def invoke_expression(command: str, args: Any, game: str = GAME_ID) -> str:
    """JavaScript evaluating one Timbre Tauri command in the WebView page."""
    arg = "undefined" if args is None else json.dumps(args, ensure_ascii=False)
    return (
        "(async()=>{"
        "const sleep=(ms)=>new Promise(r=>setTimeout(r,ms));"
        "for(let i=0;i<100;i++){"
        "if(window.__TAURI_INTERNALS__&&"
        "typeof window.__TAURI_INTERNALS__.invoke==='function')break;"
        "await sleep(200);}"
        "try{"
        "const v=await window.__TAURI_INTERNALS__.invoke("
        + json.dumps(command)
        + ","
        + arg
        + ",{headers:"
        + json.dumps({GAME_HEADER: game})
        + "});"
        "return {ok:true,value:v===undefined?null:v};"
        "}catch(e){"
        "let s;try{s=JSON.stringify(e)}catch(_){s=String(e)}"
        "return {ok:false,error:s};"
        "}})()"
    )


class TimbreClient:
    """Start Timbre hidden and invoke its native Tauri commands."""

    def __init__(
        self,
        timbre_dir: Path | str,
        *,
        payload_dir: Path | str | None = None,
        payload_ini: Path | str | None = None,
        kept_toml: Path | str | None = None,
        appdata: Path | str | None = None,
        localappdata: Path | str | None = None,
        game: str = GAME_ID,
        seed_baseline: bool = True,
        hide_windows: bool = True,
        medium_host: bool | None = None,
        start_timeout: float = 90.0,
        call_timeout: float = 45.0,
        warmup_s: float = 1.5,
        env_extra: dict[str, str] | None = None,
    ) -> None:
        self.timbre_dir = Path(timbre_dir)
        self.timbre_exe = self.timbre_dir / "timbre.exe"
        self.payload_dir = Path(payload_dir) if payload_dir else None
        self.payload_ini = Path(payload_ini) if payload_ini else None
        self.kept_toml = Path(kept_toml) if kept_toml else None
        self.game = game
        self._seed_enabled = bool(seed_baseline)
        self.hide_windows = bool(hide_windows)
        self._medium_host = medium_host
        self._host_dir: Path | None = None
        self.start_timeout = float(start_timeout)
        self.call_timeout = float(call_timeout)
        self.warmup_s = float(warmup_s)
        self.env_extra = dict(env_extra or {})

        # Resolve APPDATA roots at construction so tests can redirect them.
        self._appdata = (
            Path(appdata)
            if appdata is not None
            else Path(os.environ.get("APPDATA", ""))
        )
        self._localappdata = (
            Path(localappdata)
            if localappdata is not None
            else Path(os.environ.get("LOCALAPPDATA", ""))
        )
        self._lock = threading.RLock()
        self._proc: subprocess.Popen | None = None
        self._ws: timbre_cdp._WebSocket | None = None
        self._port: int = 0
        self._started_at: float = 0.0
        self._seeded: dict[str, object] | None = None
        self._closed = False

    # ------------------------------------------------------------------ paths
    @property
    def overtone_appdata(self) -> Path:
        return self._appdata / "Overtone"

    @property
    def overtone_payload(self) -> Path:
        return self.overtone_appdata / "payload"

    @property
    def timbre_appdata(self) -> Path:
        return self._appdata / "com.timbre.app"

    @property
    def kept_path(self) -> Path:
        return self.timbre_appdata / "releases" / "kept.toml"

    @property
    def global_config_path(self) -> Path:
        return self.timbre_appdata / "config.json"

    @property
    def game_config_path(self) -> Path:
        return self.timbre_appdata / "games" / self.game / "config.json"

    @property
    def timbre_log_path(self) -> Path:
        return self._localappdata / "Overtone" / "timbre.log"

    @property
    def is_running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    # ---------------------------------------------------------------- baseline
    def seed_baseline(self, *, force: bool = False) -> dict[str, object]:
        """Seed the first-run/offline baseline into Timbre's APPDATA.

        Copies the bundled payload and release index only when the destination
        is missing or older (lower ``kept.toml`` sequence).  A native update
        that wrote a newer index/payload is never overwritten.
        """
        report: dict[str, object] = {
            "payload_copied": [],
            "kept": "kept",
            "sequence": None,
        }
        if not self._seed_enabled and not force:
            return report
        target_payload = self.overtone_payload
        dest_seq = _release_sequence(self.kept_path)
        src_seq = _release_sequence(self.kept_toml) if self.kept_toml else None
        report["sequence"] = dest_seq if dest_seq is not None else src_seq

        from . import update_network

        installed = update_network.read_runtime_changes_version(
            target_payload / "changes.toml"
        )
        bundled = (
            update_network.read_runtime_changes_version(self.payload_dir / "changes.toml")
            if self.payload_dir else ""
        )
        seed_payload = True
        if (
            not force
            and (
                (dest_seq is not None and src_seq is not None and dest_seq > src_seq)
                or (installed and bundled and update_network.is_newer_version(installed, bundled))
            )
        ):
            # Native update moved ahead of the bundled baseline.
            seed_payload = False
            report["kept"] = "newer-native"

        if seed_payload and self.payload_dir is not None and self.payload_dir.is_dir():
            target_payload.mkdir(parents=True, exist_ok=True)
            copied: list[str] = []
            for name in BASELINE_PAYLOAD_FILES:
                source = self.payload_dir / name
                if not source.is_file():
                    continue
                target = target_payload / name
                if target.is_file() and not force:
                    # Keep an existing file of the same baseline (may have been
                    # placed by Timbre); only copy when missing.
                    continue
                try:
                    shutil.copy2(source, target)
                    copied.append(name)
                except OSError as exc:
                    startup_log.log(
                        f"timbre-client: 复制 baseline {name} 失败: {exc}",
                        "WARNING",
                    )
            report["payload_copied"] = copied
            ini_source = self.payload_ini
            ini_target = self.overtone_appdata / "payload.ini"
            if ini_source is not None and ini_source.is_file() and (
                force or not ini_target.is_file()
            ):
                try:
                    shutil.copy2(ini_source, ini_target)
                    report["payload_ini"] = "copied"
                except OSError:
                    report["payload_ini"] = "failed"
        if (
            self.kept_toml is not None
            and self.kept_toml.is_file()
            and seed_payload
            and (force or dest_seq is None or (src_seq is not None and dest_seq < src_seq))
        ):
            try:
                self.kept_path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(self.kept_toml, self.kept_path)
                report["kept"] = "copied"
            except OSError:
                report["kept"] = "failed"
        # A newer local index may be the unsigned copy written by 0.6.25.
        # Repair even if the bundled baseline is older, before WebView starts.
        try:
            if self.kept_path.is_file():
                raw = self.kept_path.read_bytes()
                fixed = update_network.restore_known_index(raw)
                if fixed and fixed != raw:
                    import tempfile

                    with tempfile.NamedTemporaryFile(
                        dir=self.kept_path.parent, delete=False
                    ) as handle:
                        handle.write(fixed)
                    temp = Path(handle.name)
                    try:
                        if self.kept_path.read_bytes() == raw:
                            os.replace(temp, self.kept_path)
                            report["kept"] = "repaired"
                            startup_log.log("timbre-client: 已恢复官方发布索引签名")
                    finally:
                        temp.unlink(missing_ok=True)
        except OSError as exc:
            startup_log.log(f"timbre-client: 恢复发布索引失败: {exc}", "WARNING")
        self._seeded = report
        return report

    def ensure_config(self) -> None:
        """Keep Timbre in check-only mode: auto_update=false, game registered."""
        path = self.global_config_path
        data: dict[str, Any] = {}
        if path.is_file():
            try:
                raw = json.loads(path.read_text(encoding="utf-8-sig"))
                if isinstance(raw, dict):
                    data = raw
            except (OSError, ValueError):
                data = {}
        changed = False
        if data.get("auto_update") is not False:
            data["auto_update"] = False
            changed = True
        games = data.get("games")
        if not isinstance(games, list):
            games = []
            data["games"] = games
            changed = True
        if self.game not in games:
            games.append(self.game)
            changed = True
        if not data.get("active_game"):
            data["active_game"] = self.game
            changed = True
        if changed or not path.is_file():
            _atomic_write_text(path, json.dumps(data, ensure_ascii=False, indent=2))

    def set_game_library(self, library: Path | str) -> None:
        """Force Timbre's per-game ``mods_root`` to *library*."""
        path = self.game_config_path
        data: dict[str, Any] = {}
        if path.is_file():
            try:
                raw = json.loads(path.read_text(encoding="utf-8-sig"))
                if isinstance(raw, dict):
                    data = raw
            except (OSError, ValueError):
                data = {}
        data["mods_root"] = str(library)
        data.setdefault("archive_folder", None)
        if "enable_on_import" not in data:
            data["enable_on_import"] = True
        _atomic_write_text(
            path, json.dumps(data, ensure_ascii=False, indent=2)
        )

    @staticmethod
    def _same_path(left: object, right: object) -> bool:
        try:
            return os.path.normcase(
                os.path.normpath(os.path.abspath(str(left)))
            ) == os.path.normcase(
                os.path.normpath(os.path.abspath(str(right)))
            )
        except Exception:
            return False

    def ensure_game_provision(
        self, library: Path | str | None = None, install: Path | str | None = None
    ) -> bool:
        """Seed missing values and keep Timbre's game folder in sync.

        Timbre remembers the game folder it was first set up with.  If the
        user reinstalls/moves the game and the launcher's configured root
        changes, leaving an old non-empty value makes ``deploy_runtime`` fail
        with ``no Wuthering Waves install is set``.  The Mod library remains
        user-controlled while its folder exists, while an existing valid
        install folder is updated to the launcher's current game root.
        Returns True when the config file was rewritten.
        """
        path = self.game_config_path
        data: dict[str, Any] = {}
        if path.is_file():
            try:
                raw = json.loads(path.read_text(encoding="utf-8-sig"))
                if isinstance(raw, dict):
                    data = raw
            except (OSError, ValueError):
                data = {}
        changed = False
        old_root = str(data.get("mods_root") or "").strip()
        if library and (not old_root or (
            not Path(old_root).exists() and Path(library).is_dir()
        )):
            data["mods_root"] = str(library)
            changed = True
        if install is not None:
            install_text = str(install).strip()
            if install_text:
                existing = str(data.get("game_folder") or "").strip()
                install_path = Path(install_text)
                should_set = not existing
                if existing and install_path.is_dir():
                    should_set = not self._same_path(existing, install_path)
                if should_set and existing != install_text:
                    data["game_folder"] = install_text
                    changed = True
        data.setdefault("archive_folder", None)
        if "tint" not in data:
            data["tint"] = [10, 20, 30, 255]
        if "enable_on_import" not in data:
            data["enable_on_import"] = True
        if changed or not path.is_file():
            _atomic_write_text(path, json.dumps(data, ensure_ascii=False, indent=2))
        return changed

    # ---------------------------------------------------------------- process
    @staticmethod
    def _is_elevated() -> bool:
        if os.name != "nt":
            return False
        try:
            import ctypes

            return bool(ctypes.windll.shell32.IsUserAnAdmin())
        except Exception:
            return False

    def _use_medium_host(self) -> bool:
        if self._medium_host is not None:
            return bool(self._medium_host)
        if os.environ.get("WUWA_TIMBRE_NO_MEDIUM") == "1":
            return False
        return os.name == "nt" and self._is_elevated()

    @staticmethod
    def _host_command_prefix() -> list[str]:
        # Nuitka may expose a fictitious python.exe and a stale argv[0]
        # after a portable update. Use the running image's own directory.
        argv0 = Path(sys.argv[0])
        packaged = "__compiled__" in globals() or getattr(sys, "frozen", False)
        if packaged and os.name == "nt":
            import ctypes

            image = ctypes.create_unicode_buffer(32768)
            size = ctypes.windll.kernel32.GetModuleFileNameW(None, image, len(image))
            if not 0 < size < len(image):
                raise TimbreUnavailable("读取启动器安装目录失败，请重新启动。")
            argv0 = Path(image.value)
        if packaged or argv0.name.lower() in ("wuwalauncher.exe", "wuwalauncher-standard.exe"):
            standard = argv0.resolve().with_name("WuWaLauncher-Standard.exe")
            if standard.is_file():
                return [str(standard)]
            raise TimbreUnavailable(
                "启动器目录缺少 WuWaLauncher-Standard.exe，请从完整包恢复该文件。"
            )
        root = Path(__file__).resolve().parents[3]
        run_py = root / "run.py"
        if run_py.is_file():
            return [sys.executable, str(run_py)]
        return [sys.executable, "-m", "wuwa_dx12_launcher"]

    def _start_medium_timbre(self, env: dict[str, str]) -> _RemoteProcess:
        """Start Timbre at medium integrity when this process is elevated.

        WebView2 cannot create its browser process inside an elevated
        process, so the hidden ``--timbre-host`` helper (spawned with
        explorer's medium token) starts Timbre and reports its PID; the
        elevated launcher then connects to the loopback DevTools port.
        """
        import json
        import tempfile
        import uuid

        from . import medium_process

        base = (
            Path(tempfile.gettempdir())
            / f"wuwa-timbre-host-{os.getpid()}-{uuid.uuid4().hex[:8]}"
        )
        base.mkdir(parents=True, exist_ok=True)
        self._host_dir = base
        request = base / "request.json"
        result = base / "ready.json"
        payload = {
            "exe": str(self.timbre_exe),
            "cwd": str(self.timbre_dir),
            "env": env,
            "result": str(result),
            "hide_windows": self.hide_windows,
            "owner_pid": os.getpid(),
        }
        request.write_text(
            json.dumps(payload, ensure_ascii=False), encoding="utf-8"
        )
        command = subprocess.list2cmdline(
            [*self._host_command_prefix(), "--timbre-host", str(request)]
        )
        try:
            cwd = Path(sys.argv[0]).resolve().parent
        except OSError:
            cwd = self.timbre_dir
        if not cwd.is_dir():
            cwd = self.timbre_dir
        startup_log.log(
            f"timbre-client: 启动中权限宿主 command={command} cwd={cwd} "
            f"request={request} result={result}"
        )
        error_box: dict[str, str] = {}

        def _spawn() -> None:
            try:
                started, _code, error = medium_process.spawn_medium(
                    command,
                    cwd=cwd,
                    env=dict(os.environ),
                    timeout=12 * 3600.0,
                )
                if not started:
                    error_box["error"] = error or "spawn_medium 失败"
            except Exception as exc:
                error_box["error"] = f"{type(exc).__name__}: {exc}"

        thread = threading.Thread(
            target=_spawn, name="timbre-medium-host", daemon=True
        )
        thread.start()
        deadline = time.time() + self.start_timeout
        data: dict | None = None
        while time.time() < deadline:
            if result.is_file():
                try:
                    parsed = json.loads(result.read_text(encoding="utf-8"))
                    if isinstance(parsed, dict):
                        data = parsed
                        break
                except (OSError, ValueError):
                    pass
            if error_box.get("error"):
                raise TimbreUnavailable(
                    f"启动中等权限 Timbre 失败：{error_box['error']}"
                )
            time.sleep(0.1)
        if data is None:
            startup_log.log(
                f"timbre-client: 等待中权限宿主超时 "
                f"（{self.start_timeout:.1f}s） result={result}",
                "WARNING",
            )
            raise TimbreUnavailable("Timbre 中等权限宿主未就绪")
        if not data.get("ok"):
            startup_log.log(
                f"timbre-client: 中权限宿主返回失败 {data}", "WARNING"
            )
            raise TimbreUnavailable(
                f"Timbre 中等权限宿主失败：{data.get('error') or '未知原因'}"
            )
        startup_log.log(
            "timbre-client: 已通过中权限宿主启动 Timbre "
            f"pid={data.get('timbre_pid')} helper={data.get('helper_pid')}"
        )
        return _RemoteProcess(
            int(data.get("timbre_pid") or 0),
            int(data.get("helper_pid") or 0),
        )

    @staticmethod
    def _popen_kwargs(env: dict[str, str]) -> dict[str, object]:
        kwargs: dict[str, object] = {
            "cwd": None,
            "env": env,
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
        }
        if os.name == "nt":
            startupinfo = subprocess.STARTUPINFO()
            startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            startupinfo.wShowWindow = 0
            kwargs["startupinfo"] = startupinfo
            flags = 0
            if hasattr(subprocess, "DETACHED_PROCESS"):
                flags |= subprocess.DETACHED_PROCESS
            if hasattr(subprocess, "CREATE_NEW_PROCESS_GROUP"):
                flags |= subprocess.CREATE_NEW_PROCESS_GROUP
            kwargs["creationflags"] = flags
        return kwargs

    def _build_env(self, port: int) -> dict[str, str]:
        env = dict(os.environ)
        if self._appdata:
            env["APPDATA"] = str(self._appdata)
        if self._localappdata:
            env["LOCALAPPDATA"] = str(self._localappdata)
        env.update(self.env_extra)
        extra = f"--remote-debugging-port={port}"
        existing = env.get("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS", "")
        env["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"] = (
            f"{existing} {extra}".strip()
        )
        from .timbre_window import isolated_webview_folder

        # Keep the hidden backend's WebView2 profile apart from the
        # installed official Timbre so both can run at once.
        env["WEBVIEW2_USER_DATA_FOLDER"] = str(
            isolated_webview_folder(self._localappdata)
        )
        return env

    def _hide_windows(self, pid: int) -> None:
        if not self.hide_windows or os.name != "nt":
            return
        try:
            from .timbre_window import hide_timbre_windows

            hide_timbre_windows(pid)
        except Exception:
            pass

    def _reap_stale_timbre(self) -> int:
        """Terminate leftover copies of *our* bundled timbre.exe.

        A surviving Timbre keeps WebView2's user-data directory locked; the
        next launch then fails to create its webview (HRESULT 0x8007139F)
        and panics.  Only processes whose image is this client's bundled
        executable are touched, so an official Timbre installation is left
        alone (it is reported by :meth:`_startup_failure_hint` instead).
        """
        if os.name != "nt":
            return 0
        try:
            import psutil
        except Exception:
            return 0
        try:
            target = os.path.normcase(str(self.timbre_exe.resolve()))
        except OSError:
            target = os.path.normcase(str(self.timbre_exe))
        stale = []
        try:
            candidates = list(psutil.process_iter(["pid", "name"]))
        except Exception:
            return 0
        for proc in candidates:
            try:
                if str(proc.info.get("name") or "").lower() != "timbre.exe":
                    continue
                image = os.path.normcase(str(Path(proc.exe()).resolve()))
                if image != target:
                    continue
                stale.append(proc)
            except Exception:
                continue
        if not stale:
            return 0
        for proc in stale:
            try:
                for child in proc.children(recursive=True):
                    try:
                        child.terminate()
                    except Exception:
                        pass
            except Exception:
                pass
            try:
                proc.terminate()
            except Exception:
                pass
        try:
            _, alive = psutil.wait_procs(stale, timeout=3.0)
            for proc in alive:
                try:
                    proc.kill()
                except Exception:
                    pass
            if alive:
                psutil.wait_procs(alive, timeout=2.0)
        except Exception:
            pass
        startup_log.log(
            f"timbre-client: 已清理残留内置 Timbre 进程 {len(stale)} 个"
            "（避免 WebView2 用户数据目录被占用）"
        )
        return len(stale)

    def _foreign_timbre_pids(self) -> list[int]:
        """Running timbre.exe processes other than our bundled executable."""
        if os.name != "nt":
            return []
        try:
            import psutil
        except Exception:
            return []
        try:
            target = os.path.normcase(str(self.timbre_exe.resolve()))
        except OSError:
            target = os.path.normcase(str(self.timbre_exe))
        foreign: list[int] = []
        try:
            candidates = list(psutil.process_iter(["pid", "name"]))
        except Exception:
            return []
        for proc in candidates:
            try:
                if str(proc.info.get("name") or "").lower() != "timbre.exe":
                    continue
                image = os.path.normcase(str(Path(proc.exe()).resolve()))
                if image != target:
                    foreign.append(int(proc.info.get("pid") or proc.pid))
            except Exception:
                continue
        return foreign

    def _startup_failure_hint(self) -> str:
        """Explain why a freshly spawned Timbre died before DevTools came up."""
        hints: list[str] = []
        foreign = self._foreign_timbre_pids()
        if foreign:
            hints.append(
                "检测到另一个 Timbre 正在运行（pid="
                + ",".join(str(pid) for pid in foreign[:4])
                + "），请先关闭它再重试"
            )
        log_path = (
            (self._localappdata / "Overtone" / "timbre.log")
            if self._localappdata
            else None
        )
        if log_path is not None and log_path.is_file():
            try:
                with log_path.open("rb") as handle:
                    handle.seek(0, os.SEEK_END)
                    size = handle.tell()
                    handle.seek(max(0, size - 8192))
                    tail = handle.read().decode("utf-8", "replace")
                for line in reversed(tail.splitlines()):
                    if "failed to create webview" in line:
                        message = line.split("failed to create webview", 1)[-1]
                        hints.append("WebView2 创建失败" + message[:160])
                        break
                    if "panicked at" in line:
                        hints.append("Timbre 崩溃：" + line.strip()[-160:])
                        break
            except OSError:
                pass
        if not hints:
            hints.append(
                f"查看 {log_path} 了解原因" if log_path else "查看 Timbre 日志了解原因"
            )
        return "；".join(hints)

    def _wait_for_page_ready(self, port: int, proc: Any) -> dict | None:
        """Wait for the DevTools page, failing fast if Timbre already exited."""
        deadline = time.time() + self.start_timeout
        while time.time() < deadline:
            slice_deadline = min(deadline, time.time() + 0.5)
            target = timbre_cdp.wait_for_page(port, slice_deadline)
            if target is not None:
                return target
            if proc is not None:
                try:
                    code = proc.poll()
                except Exception:
                    code = None
                if code is not None:
                    raise TimbreUnavailable(
                        f"隐藏 Timbre 启动后立即退出（exit={code}）："
                        + self._startup_failure_hint()
                    )
            time.sleep(0.05)
        return None

    def ensure(self) -> None:
        """Start hidden Timbre if needed and make the CDP connection ready."""
        with self._lock:
            if self._closed:
                raise TimbreUnavailable("TimbreClient 已关闭")
            if self._ws is not None and self.is_running:
                return
            self._cleanup_transport()
            if not self.timbre_exe.is_file():
                raise TimbreUnavailable(f"找不到 Timbre：{self.timbre_exe}")
            self.seed_baseline()
            self.ensure_config()
            if self._appdata:
                try:
                    self._appdata.mkdir(parents=True, exist_ok=True)
                except OSError:
                    pass
            if self._localappdata:
                try:
                    (self._localappdata / "Overtone").mkdir(
                        parents=True, exist_ok=True
                    )
                except OSError:
                    pass
            self._reap_stale_timbre()
            port = timbre_cdp.free_port()
            env = self._build_env(port)
            medium = self._use_medium_host()
            if medium:
                proc = self._start_medium_timbre(env)
            else:
                kwargs = self._popen_kwargs(env)
                kwargs["cwd"] = str(self.timbre_dir)
                try:
                    proc = subprocess.Popen(
                        [str(self.timbre_exe)],
                        **kwargs,  # type: ignore[arg-type]
                    )
                except OSError as exc:
                    raise TimbreUnavailable(f"启动 Timbre 失败：{exc}") from exc
            self._proc = proc
            self._port = port
            self._started_at = time.monotonic()
            if not medium:
                self._hide_windows(proc.pid)
            try:
                target = self._wait_for_page_ready(port, proc)
                if target is None:
                    raise TimbreUnavailable(
                        f"Timbre DevTools 页面未就绪（port={port}）："
                        + self._startup_failure_hint()
                    )
                ws = timbre_cdp._WebSocket(
                    target["webSocketDebuggerUrl"], timeout=60.0
                )
                time.sleep(max(0.0, self.warmup_s))
                self._ws = ws
                startup_log.log(
                    f"timbre-client: Timbre 已启动 pid={proc.pid} port={port}"
                )
            except Exception:
                self._cleanup_transport()
                raise

    def _cleanup_transport(self) -> None:
        ws = self._ws
        self._ws = None
        if ws is not None:
            try:
                ws.close()
            except Exception:
                pass
        proc = self._proc
        self._proc = None
        if proc is not None:
            try:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(3)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        try:
                            proc.wait(2)
                        except subprocess.TimeoutExpired:
                            pass
            except Exception:
                pass
        self._port = 0
        host_dir = self._host_dir
        self._host_dir = None
        if host_dir is not None:
            try:
                shutil.rmtree(host_dir, ignore_errors=True)
            except Exception:
                pass

    def close(self) -> None:
        self._closed = True
        # Unblock an in-flight invoke (e.g. a slow look_at_releases network
        # check holding the lock) so exiting does not wait for its timeout.
        ws = self._ws
        if ws is not None:
            try:
                ws.close()
            except Exception:
                pass
        acquired = self._lock.acquire(timeout=1.0)
        try:
            self._cleanup_transport()
        finally:
            if acquired:
                self._lock.release()

    def restart(self) -> None:
        with self._lock:
            self._closed = False
            self._cleanup_transport()
            self.ensure()

    def stand_down(self) -> None:
        """Stop the hidden backend but leave this client ready to start later.

        Used after a self-update so the new executable is unlocked and no new
        Timbre window is launched during the update; the next IPC call starts
        the updated hidden backend lazily.
        """
        with self._lock:
            self._closed = False
            self._cleanup_transport()

    # ----------------------------------------------------------------- invoke
    def invoke(
        self,
        command: str,
        args: Any = None,
        *,
        timeout: float | None = None,
        game: str | None = None,
    ) -> Any:
        """Invoke one native Timbre command and return its value."""
        with self._lock:
            self.ensure()
            ws = self._ws
            if ws is None:
                raise TimbreUnavailable("Timbre CDP 连接不可用")
            # timbre_cdp._evaluate compares against wall-clock time.time().
            deadline = time.time() + (
                float(timeout) if timeout is not None else self.call_timeout
            )
            expression = invoke_expression(command, args, game or self.game)
            try:
                result = timbre_cdp._evaluate(ws, expression, deadline)
            except Exception as exc:
                self._cleanup_transport()
                raise TimbreUnavailable(
                    f"Timbre IPC 调用 {command} 失败：{exc}"
                ) from exc
            if result is None:
                self._cleanup_transport()
                raise TimbreUnavailable(
                    f"Timbre IPC 调用 {command} 超时或连接断开"
                )
            if result.get("ok"):
                return result.get("value")
            raise parse_timbre_error(command, str(result.get("error") or ""))

    # Backwards-friendly alias.
    call = invoke

    def __enter__(self) -> "TimbreClient":
        self.ensure()
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()
