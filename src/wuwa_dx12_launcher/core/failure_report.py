"""Upload DX12 Overtone launch failures to the isolated WuWa server.

Only failures of the second launch mode (``overtone``) are reported, as
requested.  The report is queued under ``<logs>/failure-reports`` first and
then uploaded to ``<remote_base_url>/v1/reports``; failed uploads stay queued
and are retried on the next launcher start.  Nothing here touches Tk and all
network work runs on a daemon thread.
"""

from __future__ import annotations

import json
import os
import platform
import re
import secrets
import sys
import threading
import traceback
from datetime import datetime
from pathlib import Path
from typing import Any

from . import remote_http, startup_log

REPORT_SCHEMA = 1
CLIENT_TOKEN = "wuwa-launcher-v1"
REPORT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{8,96}$")
MAX_LOG_TAIL = 192 * 1024
MAX_TOTAL_LOG_BYTES = 1_500_000
MAX_PENDING = 20

_SAFE_CONFIG_FIELDS = (
    "game_root",
    "wwmi_dir",
    "xxmi_exe",
    "mode",
    "resource_tier",
    "resource_tier_user_set",
    "payload_version",
    "portable",
    "bootstrapped",
    "overtone_payload",
    "overtone_official",
    "overtone_native_backend",
    "overtone_update_check",
    "overtone_start_client_directly",
    "overtone_elevated_direct",
    "overtone_follow_game_tier",
    "overtone_tier_fallback",
    "overtone_library",
    "overtone_sync_mods",
    "overtone_auto_intake",
    "overtone_shadow_intake",
    "overtone_bridge",
    "timbre_exe",
    "reshade_enabled",
    "debug_log",
)


def _tail_file(path: Path, limit: int) -> tuple[str, int, bool] | None:
    try:
        if not path.is_file():
            return None
        size = path.stat().st_size
        with path.open("rb") as handle:
            if size > limit:
                handle.seek(size - limit)
            data = handle.read(limit)
        text = data.decode("utf-8", errors="replace")
        truncated = size > limit
        if truncated and "\n" in text:
            text = text.split("\n", 1)[1]
        return text, size, truncated
    except OSError:
        return None


def _safe_config(config: Any) -> dict[str, Any]:
    if config is None:
        return {}
    out: dict[str, Any] = {}
    for name in _SAFE_CONFIG_FIELDS:
        try:
            value = getattr(config, name)
        except Exception:
            continue
        if isinstance(value, (str, int, float, bool)) or value is None:
            out[name] = value
    return out


def build_context(
    app: Any = None, *, version: str = "", logs_dir: Path | str | None = None
) -> dict[str, Any]:
    """Snapshot safe primitives in the UI thread for the upload worker."""
    config = getattr(app, "config", None) if app is not None else None
    paths = getattr(app, "paths", None) if app is not None else None
    resolved_logs = ""
    if logs_dir:
        resolved_logs = str(logs_dir)
    elif paths is not None:
        try:
            resolved_logs = str(paths.logs)
        except Exception:
            resolved_logs = ""
    local = os.environ.get("LOCALAPPDATA", "")
    return {
        "version": str(version or ""),
        "computer": platform.node(),
        "user": os.environ.get("USERNAME", ""),
        "platform": platform.platform(),
        "python": sys.version.replace("\n", " "),
        "argv": list(sys.argv),
        "executable": sys.executable,
        "argv0": sys.argv[0] if sys.argv else "",
        "logs_dir": resolved_logs,
        "localappdata": local,
        "config": _safe_config(config),
    }


def _collect_log_sources(context: dict[str, Any]) -> list[tuple[str, Path]]:
    sources: list[tuple[str, Path]] = []
    seen: set[str] = set()
    used_names: set[str] = set()

    def add(name: str, path: Path | str | None) -> None:
        if not path:
            return
        candidate = Path(path)
        try:
            key = str(candidate.resolve()).lower()
        except OSError:
            key = str(candidate).lower()
        if key in seen:
            return
        seen.add(key)
        unique = name
        counter = 2
        while unique in used_names:
            unique = f"{name}#{counter}"
            counter += 1
        used_names.add(unique)
        sources.append((unique, candidate))

    log_dirs: list[Path] = []
    logs_dir = str(context.get("logs_dir") or "")
    if logs_dir:
        log_dirs.append(Path(logs_dir))
    try:
        for directory in startup_log.candidate_dirs():
            if directory not in log_dirs:
                log_dirs.append(directory)
    except Exception:
        pass
    for directory in log_dirs:
        add(f"{directory.name}/startup.log", directory / "startup.log")
        add(f"{directory.name}/startup.log.1", directory / "startup.log.1")
        add(f"{directory.name}/last-run.json", directory / "last-run.json")
        add(f"{directory.name}/launcher.log", directory / "launcher.log")
        try:
            crashes = sorted(
                directory.glob("crash-*.txt"),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )[:4]
        except OSError:
            crashes = []
        for item in crashes:
            add(f"{directory.name}/{item.name}", item)

    local = str(context.get("localappdata") or "")
    if local:
        overtone = Path(local) / "Overtone"
        add("overtone/timbre.log", overtone / "timbre.log")
        add("overtone/overtone.log", overtone / "wuwa" / "overtone.log")
        add(
            "overtone/overtone-native-crash.txt",
            overtone / "wuwa" / "overtone-native-crash.txt",
        )
        add(
            "overtone/CrashReportClient.log",
            Path(local) / "CrashReportClient" / "Saved" / "Logs" / "CrashReportClient.log",
        )

    cfg = context.get("config") or {}
    wwmi = str(cfg.get("wwmi_dir") or "")
    if wwmi:
        add("wwmi/ReShade.log", Path(wwmi) / "reshade" / "ReShade.log")
        add("wwmi/d3dx.log", Path(wwmi) / "d3dx.log")
        add("wwmi/d3d11_log.txt", Path(wwmi) / "d3d11_log.txt")
    game = str(cfg.get("game_root") or "")
    if game:
        win64 = Path(game) / "Client" / "Binaries" / "Win64"
        add("game/ReShade.log", win64 / "ReShade.log")
        logs = Path(game) / "Client" / "Saved" / "Logs"
        try:
            recent = sorted(
                logs.glob("Client*.log"),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )[:2]
        except OSError:
            recent = []
        for item in recent:
            add(f"game/{item.name}", item)
    return sources


def _collect_logs(context: dict[str, Any]) -> dict[str, dict[str, Any]]:
    logs: dict[str, dict[str, Any]] = {}
    remaining = MAX_TOTAL_LOG_BYTES
    for name, path in _collect_log_sources(context):
        if remaining <= 0:
            break
        limit = min(MAX_LOG_TAIL, remaining)
        result = _tail_file(path, limit)
        if result is None:
            continue
        text, size, truncated = result
        logs[name] = {
            "path": str(path),
            "size": size,
            "truncated": truncated,
            "text": text,
        }
        remaining -= len(text.encode("utf-8", errors="replace"))
    return logs


def _traceback_text(exc: BaseException) -> str:
    try:
        return "".join(
            traceback.format_exception(type(exc), exc, exc.__traceback__)
        )[:32000]
    except Exception:
        return ""


def build_report(
    exc: BaseException,
    *,
    target: str = "overtone",
    trigger: str = "start_failed",
    context: dict[str, Any],
    report_id: str | None = None,
    logs_dir: Path | str | None = None,
) -> dict[str, Any]:
    rid = str(report_id or "").strip()
    if not rid or not REPORT_ID_RE.match(rid):
        rid = (
            datetime.now().strftime("wr_%Y%m%d_%H%M%S")
            + f"_{os.getpid()}_{secrets.token_hex(3)}"
        )
    code = str(getattr(exc, "code", "") or "")
    message = str(getattr(exc, "message", "") or "")
    hint = str(getattr(exc, "hint", "") or "")
    detail = str(getattr(exc, "detail", "") or "")
    error = {
        "type": type(exc).__name__,
        "code": code,
        "message": message,
        "hint": hint,
        "detail": detail,
        "str": str(exc),
        "traceback": _traceback_text(exc),
    }
    ctx = dict(context or {})
    if logs_dir is not None:
        ctx["logs_dir"] = str(logs_dir)
    return {
        "schema": REPORT_SCHEMA,
        "id": rid,
        "created": datetime.now().astimezone().isoformat(timespec="seconds"),
        "version": str(ctx.get("version") or ""),
        "target": str(target or ""),
        "modeLabel": "DX12 Overtone" if target == "overtone" else str(target or ""),
        "trigger": str(trigger or ""),
        "computer": str(ctx.get("computer") or ""),
        "user": str(ctx.get("user") or ""),
        "error": error,
        "context": ctx,
        "logs": _collect_logs(ctx),
    }


def post_report(
    payload: dict[str, Any],
    base_url: str,
    *,
    token: str = CLIENT_TOKEN,
    timeout: tuple[float, float] = (4.0, 15.0),
) -> dict[str, Any]:
    base = remote_http.normalize_base_url(base_url)
    if not base:
        return {"ok": False, "error": "empty base_url"}
    url = base + "v1/reports"
    headers = {
        "Content-Type": "application/json",
        "User-Agent": "WuWaLauncher/failure-report",
    }
    if token:
        headers["X-Wuwa-Token"] = token
    response = None
    try:
        response = remote_http.request(
            "POST",
            url,
            json_body=payload,
            headers=headers,
            timeout=timeout,
        )
        raw = response.text
        data: dict[str, Any] = {}
        try:
            parsed = response.json()
            if isinstance(parsed, dict):
                data = parsed
        except Exception:
            pass
        if 200 <= int(response.status_code) < 300 and data.get("ok"):
            return {
                "ok": True,
                "id": str(data.get("id") or payload.get("id") or ""),
                "bytes": int(data.get("bytes") or 0),
            }
        return {
            "ok": False,
            "status": int(response.status_code),
            "error": str(data.get("error") or raw[:200] or f"HTTP {response.status_code}"),
        }
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"{type(exc).__name__}: {str(exc)[:200]}"}
    finally:
        if response is not None:
            remote_http.close_response(response)


def pending_reports_dir(logs_dir: Path | str | None = None) -> Path | None:
    base: Path | None = None
    if logs_dir:
        base = Path(logs_dir)
    else:
        try:
            candidates = startup_log.candidate_dirs()
            base = candidates[0] if candidates else None
        except Exception:
            base = None
    if base is None:
        return None
    target = base / "failure-reports"
    try:
        target.mkdir(parents=True, exist_ok=True)
    except OSError:
        return None
    return target


def _write_pending(directory: Path, payload: dict[str, Any]) -> Path | None:
    try:
        directory.mkdir(parents=True, exist_ok=True)
        target = directory / f"{payload['id']}.json"
        tmp = target.with_suffix(".json.tmp")
        tmp.write_text(
            json.dumps(payload, ensure_ascii=False, default=str),
            encoding="utf-8",
        )
        os.replace(tmp, target)
        files = sorted(
            directory.glob("*.json"),
            key=lambda p: p.stat().st_mtime,
        )
        for stale in files[:-MAX_PENDING]:
            try:
                stale.unlink()
            except OSError:
                pass
        return target
    except OSError:
        return None


def send_pending_reports(
    base_url: str,
    logs_dir: Path | str | None = None,
    *,
    token: str = CLIENT_TOKEN,
    max_items: int = 10,
) -> dict[str, int]:
    directory = pending_reports_dir(logs_dir)
    if directory is None:
        return {"sent": 0, "failed": 0, "remaining": 0}
    try:
        files = sorted(
            directory.glob("*.json"),
            key=lambda p: p.stat().st_mtime,
        )[: max(1, int(max_items))]
    except OSError:
        files = []
    sent = 0
    failed = 0
    for path in files:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            try:
                path.unlink()
            except OSError:
                pass
            continue
        if not isinstance(payload, dict):
            try:
                path.unlink()
            except OSError:
                pass
            continue
        result = post_report(payload, base_url, token=token)
        if result.get("ok"):
            sent += 1
            try:
                path.unlink()
            except OSError:
                pass
            startup_log.log(
                f"failure-report: 已上传 id={payload.get('id')} "
                f"target={payload.get('target')} bytes={result.get('bytes', 0)}"
            )
        else:
            failed += 1
            startup_log.log(
                f"failure-report: 上传失败 id={payload.get('id')} "
                f"error={result.get('error')}",
                "WARNING",
            )
    try:
        remaining = len(list(directory.glob("*.json")))
    except OSError:
        remaining = 0
    return {"sent": sent, "failed": failed, "remaining": remaining}


def report_launch_failure_async(
    exc: BaseException,
    *,
    target: str,
    trigger: str = "start_failed",
    app: Any = None,
    base_url: str,
    version: str = "",
    logs_dir: Path | str | None = None,
    token: str = CLIENT_TOKEN,
) -> threading.Thread | None:
    base = remote_http.normalize_base_url(base_url)
    if not base:
        return None
    context = build_context(app, version=version, logs_dir=logs_dir)

    def worker() -> None:
        try:
            payload = build_report(
                exc,
                target=target,
                trigger=trigger,
                context=context,
                logs_dir=logs_dir,
            )
            directory = pending_reports_dir(logs_dir)
            if directory is not None:
                _write_pending(directory, payload)
            startup_log.log(
                f"failure-report: 准备上传 id={payload['id']} "
                f"target={payload['target']} logs={len(payload.get('logs') or {})}"
            )
            result = post_report(payload, base, token=token)
            if result.get("ok"):
                if directory is not None:
                    try:
                        (directory / f"{payload['id']}.json").unlink()
                    except OSError:
                        pass
                startup_log.log(
                    f"failure-report: 已上传 id={payload['id']} "
                    f"bytes={result.get('bytes', 0)}"
                )
            else:
                startup_log.log(
                    f"failure-report: 上传失败 id={payload['id']} "
                    f"error={result.get('error')}（已保存到本地队列）",
                    "WARNING",
                )
        except Exception as exc2:  # noqa: BLE001
            startup_log.log(f"failure-report: 上报异常: {exc2}", "WARNING")

    thread = threading.Thread(
        target=worker, name="wuwa-failure-report", daemon=True
    )
    thread.start()
    return thread


def flush_pending_reports_async(
    base_url: str,
    logs_dir: Path | str | None = None,
    *,
    token: str = CLIENT_TOKEN,
) -> threading.Thread | None:
    base = remote_http.normalize_base_url(base_url)
    if not base:
        return None

    def worker() -> None:
        try:
            result = send_pending_reports(base, logs_dir, token=token)
            if result["sent"] or result["failed"]:
                startup_log.log(
                    "failure-report: 队列重试完成 "
                    f"sent={result['sent']} failed={result['failed']} "
                    f"remaining={result['remaining']}"
                )
        except Exception as exc:  # noqa: BLE001
            startup_log.log(f"failure-report: 队列重试异常: {exc}", "WARNING")

    thread = threading.Thread(
        target=worker, name="wuwa-failure-report-flush", daemon=True
    )
    thread.start()
    return thread
