"""Medium-integrity Timbre worker.

Timbre's WebView2 refuses to create its browser process when Timbre itself is
elevated, so the DevTools port never opens.  The elevated bridge therefore
starts this launcher again with explorer.exe's medium token and a request
file; this worker runs the usual Frida guard against the shadow stage and
writes back what the bridge needs to finish the import.
"""

from __future__ import annotations

import json
from pathlib import Path

from . import startup_log


def run_worker(request_path: Path | str) -> int:
    request = Path(request_path)
    result_path: Path | None = None
    result: dict[str, object] = {"ok": False, "text": "", "reason": ""}
    try:
        data = json.loads(request.read_text(encoding="utf-8"))
        result_path = Path(data["result"])
        from .timbre_guard import TimbreGuardRunner

        runner = TimbreGuardRunner(Path(data["exe"]), game_pid=0)
        ok, text = runner.run(
            Path(data.get("work") or "."),
            dict(data.get("env") or {}),
            float(data.get("timeout") or 180.0),
        )
        result = {
            "ok": bool(ok),
            "text": text[-8000:],
            "reason": runner.last.reason,
            "waited_ms": runner.last.waited_ms,
            "cdp_written": runner.last.cdp_written,
            "cdp_already": runner.last.cdp_already,
            "gate": runner.last.gate_patched,
            "scan": runner.last.scan_patched,
        }
    except Exception as exc:
        result["reason"] = f"{type(exc).__name__}: {exc}"
    startup_log.log(
        "timbre-worker: "
        + ("完成" if result.get("ok") else "失败")
        + f" reason={result.get('reason', '')!r} "
        + f"cdp={result.get('cdp_written')}/{result.get('cdp_already')}"
    )
    if result_path is not None:
        try:
            result_path.parent.mkdir(parents=True, exist_ok=True)
            result_path.write_text(
                json.dumps(result, ensure_ascii=False), encoding="utf-8"
            )
        except OSError as exc:
            startup_log.log(f"timbre-worker: 写结果失败 {exc}", "WARNING")
            return 1
    return 0
