from __future__ import annotations

import collections
import logging
import os
import sys
import traceback
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

from . import startup_log
from .models import EnvironmentReport

LOGGER_NAME = "wuwa_dx12_launcher"

#: Last records kept in memory so diagnostics can include them even when the
#: on-disk log cannot be written (locked file, read-only media, AV).
_recent: collections.deque[str] = collections.deque(maxlen=1000)


class _MemoryHandler(logging.Handler):
    def __init__(self) -> None:
        super().__init__(level=logging.DEBUG)

    def emit(self, record: logging.LogRecord) -> None:
        try:
            _recent.append(self.format(record))
        except Exception:
            pass


class _EarlyMirrorHandler(logging.Handler):
    """Mirror records into startup.log even if the normal log dir differs."""

    def __init__(self, stream) -> None:
        super().__init__(level=logging.DEBUG)
        self._stream = stream

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self._stream.write(self.format(record) + "\n")
            self._stream.flush()
        except (OSError, ValueError, AttributeError):
            pass


def setup_logging(log_dir: Path, debug: bool = False) -> logging.Logger:
    # Guarantee startup.log exists even when Application was constructed
    # without run.py/__main__ (tests, IDE, embedded launcher).
    if startup_log.log_path() is None:
        startup_log.bootstrap()
    logger = logging.getLogger(LOGGER_NAME)
    logger.setLevel(logging.DEBUG if debug else logging.INFO)
    logger.propagate = False
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        try:
            handler.close()
        except Exception:
            pass

    formatter = logging.Formatter(
        "%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    file_error: str | None = None
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
        file_handler = RotatingFileHandler(
            log_dir / "launcher.log",
            maxBytes=4 * 1024 * 1024,
            backupCount=5,
            encoding="utf-8",
        )
        file_handler.setLevel(logging.DEBUG)
        file_handler.setFormatter(formatter)
        logger.addHandler(file_handler)
    except OSError as exc:
        # Keep running; startup.log and the memory buffer still hold records.
        file_error = str(exc)

    if sys.stderr is not None:
        console = logging.StreamHandler(stream=sys.stderr)
        console.setLevel(logging.DEBUG if debug else logging.INFO)
        console.setFormatter(formatter)
        logger.addHandler(console)

    early_stream = startup_log.get_log_file()
    if early_stream is not None:
        mirror = _EarlyMirrorHandler(early_stream)
        mirror.setFormatter(formatter)
        logger.addHandler(mirror)

    memory = _MemoryHandler()
    memory.setFormatter(formatter)
    logger.addHandler(memory)

    startup_log.install_hooks()
    logger.info(
        "日志系统就绪 logs=%s startup=%s debug=%s",
        log_dir,
        startup_log.log_path(),
        debug,
    )
    if file_error:
        logger.error("无法写入 %s\\launcher.log: %s", log_dir, file_error)
    logger.info(
        "启动环境 argv=%r cwd=%s exe=%s frozen=%s",
        sys.argv,
        os.getcwd() if _cwd_ok() else "<unavailable>",
        sys.executable,
        bool(getattr(sys, "frozen", False)),
    )
    return logger


def _cwd_ok() -> bool:
    try:
        os.getcwd()
        return True
    except OSError:
        return False


def get_logger() -> logging.Logger:
    return logging.getLogger(LOGGER_NAME)


def recent_log_text(limit: int = 1000) -> str:
    lines = list(_recent)
    if limit > 0:
        lines = lines[-limit:]
    return "\n".join(lines)


def log_error(context: str, exc: BaseException) -> None:
    get_logger().error(
        "%s: %s\n%s",
        context,
        exc,
        "".join(traceback.format_exception(type(exc), exc, exc.__traceback__)),
    )
    startup_log.log_exception(exc, context)


def install_tk_hooks(widget) -> None:
    """Route Tk callback exceptions into the log instead of a lost stderr."""

    def _report(exc_type, exc_value, exc_tb) -> None:
        text = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
        get_logger().critical("界面回调异常（已捕获）:\n%s", text)
        startup_log.log("Tk 回调异常:\n" + text, "ERROR")
        startup_log._write_crash_file(text)
        try:
            from tkinter import messagebox

            messagebox.showerror(
                "启动器内部错误",
                f"{exc_type.__name__}: {exc_value}\n\n日志: {startup_log.log_path()}",
            )
        except Exception:
            pass

    try:
        widget.report_callback_exception = _report
    except Exception:
        pass


def log_report(report: EnvironmentReport) -> None:
    logger = get_logger()
    logger.info("环境检测结果 ready=%s", report.ready)
    if report.game:
        logger.info("游戏根目录: %s", report.game.root)
    if report.wwmi.path:
        logger.info("WWMI: %s (版本 %s)", report.wwmi.path, report.wwmi.version or "未知")
    if report.reshade.dll:
        logger.info(
            "ReShade: %s (%s, %s)",
            report.reshade.dll,
            report.reshade.product_name or "未知",
            report.reshade.version_text or "未知",
        )
    if report.addon.path:
        logger.info(
            "Add-on: %s (版本 %s, add-on支持=%s, 日志=%s)",
            report.addon.path,
            report.addon.version or "未知",
            report.addon.build_supported,
            report.addon.log_status or "未知",
        )
    for tier in report.tiers:
        logger.info("画质档位 %s: %s", tier.label, "已安装" if tier.installed else "未安装")
    for warning in report.warnings:
        logger.warning("警告: %s", warning)
    for issue in report.issues:
        logger.error("问题 %s: %s | %s", issue.code, issue.message, issue.hint)


def snapshot(report: EnvironmentReport) -> dict[str, Any]:
    return report.to_dict()
