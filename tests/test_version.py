from __future__ import annotations

import tomllib
import unittest
from pathlib import Path

from wuwa_dx12_launcher import __version__


class VersionTests(unittest.TestCase):
    def test_package_version_matches_pyproject(self) -> None:
        """The UI title and the release zip must not drift apart again.

        0.5.11 was bumped in pyproject.toml only; every build kept showing
        0.5.10 because the window reads ``__version__``.
        """
        root = Path(__file__).resolve().parents[1]
        data = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
        self.assertEqual(__version__, data["project"]["version"])


if __name__ == "__main__":
    unittest.main()
