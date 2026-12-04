from __future__ import annotations

import os
import sys
import traceback
from pathlib import Path


def _fallback_write(exc: BaseException) -> None:
    """Last resort when even startup_log could not be imported."""
    try:
        text = "".join(
            traceback.format_exception(type(exc), exc, exc.__traceback__)
        )
        target = Path(os.environ.get("TEMP", ".")) / "WuWaLauncher-boot-failure.txt"
        target.write_text(
            f"argv={sys.argv!r}\ncwd={os.getcwd()}\nexe={sys.executable}\n{text}",
            encoding="utf-8",
            errors="backslashreplace",
        )
    except Exception:
        pass


def _compiled() -> bool:
    return bool(
        "__compiled__" in globals()
        or getattr(sys, "frozen", False)
        or getattr(sys, "_nuitka_binary_dir", None)
        or hasattr(sys, "compiled")
    )


def _enable_dpi_awareness() -> None:
    """Make the packaged exe DPI-aware before Tk starts.

    Without this, Windows virtualizes the window to ~96 DPI while
    CustomTkinter still scales widgets for the 150% display: the window ends
    up 634x546 with ~819 px of content and the bottom of the window is cut.
    python.exe carries this manifest; the Nuitka exe did not.
    """
    if os.name != "nt":
        return
    import ctypes

    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # per-monitor
        return
    except Exception:
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


def _start():
    root = Path(__file__).resolve().parent
    src = root / "src"
    # Never mix source files into a compiled build: on the build machine the
    # source tree still exists, but the shipped exe must use bundled modules.
    if not _compiled() and src.is_dir() and str(src) not in sys.path:
        sys.path.insert(0, str(src))
    from wuwa_dx12_launcher.core import startup_log

    startup_log.bootstrap()
    startup_log.mark_phase("run-entry")
    return startup_log


def main() -> int:
    _enable_dpi_awareness()
    try:
        startup_log = _start()
    except BaseException as exc:  # pragma: no cover - environment broken
        _fallback_write(exc)
        raise

    startup_log.log(f"run.py: 准备导入 CLI，argv={sys.argv!r}")
    try:
        from wuwa_dx12_launcher.cli import main as cli_main
    except BaseException as exc:
        startup_log.log_exception(exc, "导入启动器模块失败")
        startup_log.show_fatal_box(
            "启动器加载失败",
            f"{type(exc).__name__}: {exc}\n\n"
            f"日志: {startup_log.log_path()}\n"
            "请把这个 startup.log 发回。",
        )
        raise

    startup_log.mark_phase("cli-imported")
    try:
        code = cli_main()
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else 0
        startup_log.log(f"run.py: CLI 触发退出 code={code}")
    except BaseException as exc:
        startup_log.log_exception(exc, "启动器运行失败")
        startup_log.show_fatal_box(
            "启动器发生错误",
            f"{type(exc).__name__}: {exc}\n\n日志: {startup_log.log_path()}",
        )
        raise
    startup_log.mark_phase("exit", code=int(code or 0))
    startup_log.close()
    return int(code or 0)


if __name__ == "__main__":
    raise SystemExit(main())
