from __future__ import annotations

import sys

from .core import startup_log

startup_log.bootstrap()
startup_log.mark_phase("module-entry")

from .cli import main  # noqa: E402

if __name__ == "__main__":
    try:
        code = main()
    except BaseException as exc:
        startup_log.log_exception(exc, "python -m 运行失败")
        raise
    startup_log.mark_phase("exit", code=code)
    startup_log.close()
    sys.exit(code)
