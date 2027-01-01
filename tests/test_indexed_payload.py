import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tools import build_payload


class IndexedPayloadTests(unittest.TestCase):
    def test_matching_files_only_and_reject_drift(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp)
            dest = src / "out"
            marker = 'product = "runtime"\nversion = "27.101.0"\n'
            (src / "changes.toml").write_text(marker, encoding="utf-8")
            index = '[[release]]\nproduct = "timbre"\nversion = "27.101.0"\n'
            index += "[[release]]\n" + marker
            for name in ("changes.toml", "overtone-d3d12-runtime.dll",
                         "overtone.settings.json", "dxcompiler.dll",
                         "dxilconv.dll", "d3d10warp.dll"):
                if name != "changes.toml":
                    (src / name).write_bytes(name.encode())
                digest = hashlib.sha256((src / name).read_bytes()).hexdigest()
                index += (
                    f'[[release.file]]\nname = "{name}"\n'
                    f'url = "https://example.com/{name}"\nsha256 = "{digest}"\n'
                )
            (src / "kept.toml").write_bytes(index.encode())
            (src / "private.ini").write_bytes(b"private")
            with mock.patch.object(build_payload.timbre_update, "display_version") as version:
                version.return_value = "26.1224.0"
                with self.assertRaisesRegex(SystemExit, "Timbre"):
                    build_payload.stage_indexed_runtime(src, dest, src)
                version.return_value = "27.101.0"
                self.assertEqual(build_payload.stage_indexed_runtime(src, dest, src), "27.101.0")
                self.assertEqual((dest / "kept.toml").read_bytes(), index.encode())
                self.assertFalse((dest / "private.ini").exists())
                (src / "overtone-d3d12-runtime.dll").write_bytes(b"wrong")
                with self.assertRaisesRegex(SystemExit, "SHA-256"):
                    build_payload.stage_indexed_runtime(src, dest, src)
