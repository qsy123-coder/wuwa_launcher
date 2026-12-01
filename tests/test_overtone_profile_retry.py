from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from wuwa_dx12_launcher.core import overtone_mods


class ReplaceRetryTests(unittest.TestCase):
    def test_sharing_violation_is_retried(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            temp = Path(tmp) / "a.tmp"
            target = Path(tmp) / "a.txt"
            temp.write_text("new", encoding="utf-8")
            target.write_text("old", encoding="utf-8")
            real = os.replace
            attempts = {"n": 0}

            def flaky(src, dst):
                attempts["n"] += 1
                if attempts["n"] < 3:
                    exc = PermissionError("sharing violation")
                    exc.winerror = 32
                    raise exc
                return real(src, dst)

            with mock.patch.object(overtone_mods.os, "replace", side_effect=flaky):
                overtone_mods._replace_with_retry(temp, target)
            self.assertEqual(attempts["n"], 3)
            self.assertEqual(target.read_text(encoding="utf-8"), "new")

    def test_non_sharing_error_is_not_retried(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            temp = Path(tmp) / "a.tmp"
            target = Path(tmp) / "a.txt"
            temp.write_text("new", encoding="utf-8")

            def broken(src, dst):
                raise OSError("disk gone")

            with mock.patch.object(overtone_mods.os, "replace", side_effect=broken):
                with self.assertRaises(OSError):
                    overtone_mods._replace_with_retry(temp, target)


if __name__ == "__main__":
    unittest.main()
