from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from PIL import Image

from wuwa_dx12_launcher.core import mod_thumbs


def _write_image(path: Path, size=(64, 40), color=(120, 80, 40)) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", size, color).save(path)
    return path


class CoverDetectionTests(unittest.TestCase):
    def test_priority_prefers_jasm_cover_then_preview_then_cover(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_image(root / "cover.jpg")
            _write_image(root / "preview.png")
            _write_image(root / ".JASM_Cover.jpeg")
            self.assertEqual(
                mod_thumbs.detect_preview_image(root).name, ".JASM_Cover.jpeg"
            )
            (root / ".JASM_Cover.jpeg").unlink()
            self.assertEqual(
                mod_thumbs.detect_preview_image(root).name, "preview.png"
            )
            (root / "preview.png").unlink()
            self.assertEqual(mod_thumbs.detect_preview_image(root).name, "cover.jpg")

    def test_ignores_non_image_extensions_and_falls_back_one_level(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "preview.txt").write_text("not an image", encoding="utf-8")
            _write_image(root / "Variant" / "preview.jpg")
            found = mod_thumbs.detect_preview_image(root)
            self.assertIsNotNone(found)
            self.assertEqual(found.name, "preview.jpg")
            self.assertEqual(found.parent.name, "Variant")

    def test_cover_field_wins_and_escape_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            mod = base / "Mods" / "MyMod"
            cover = _write_image(mod / ".timbre" / "cover.jpg")
            outside = _write_image(base / "secret.png")
            self.assertEqual(
                mod_thumbs.resolve_mod_cover(
                    {"path": str(mod), "cover": ".timbre/cover.jpg"}
                ),
                cover,
            )
            escaped = mod_thumbs.resolve_mod_cover(
                {"path": str(mod), "cover": "../secret.png"}
            )
            self.assertEqual(escaped, cover)
            self.assertNotEqual(escaped, outside)

    def test_attach_metadata_and_cache_key(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mod_dir = Path(tmp) / "Mods" / "Demo"
            cover = _write_image(mod_dir / "preview.png")
            mods = [{"path": str(mod_dir), "cover": "preview.png"}, {"path": str(tmp)}]
            mod_thumbs.attach_cover_metadata(mods, Path(tmp) / "Mods")
            self.assertEqual(mods[0]["_thumb_path"], str(cover))
            self.assertTrue(mods[0]["_thumb_key"])
            self.assertEqual(mods[1]["_thumb_path"], "")
            self.assertEqual(mods[1]["_thumb_key"], "")
            key = mod_thumbs.cover_cache_key(cover)
            self.assertEqual(len(key), 3)


class ThumbnailDecodeTests(unittest.TestCase):
    def test_load_thumbnail_fits_exact_size_and_composites_alpha(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "preview.png"
            image = Image.new("RGBA", (300, 100), (255, 0, 0, 128))
            image.save(path)
            thumb = mod_thumbs.load_thumbnail(path, 96, 60)
            self.assertEqual(thumb.size, (96, 60))
            self.assertEqual(thumb.mode, "RGB")
            # Transparent red composited over white -> pinkish, not black.
            r, g, b = thumb.getpixel((48, 30))
            self.assertGreater(r, 200)
            self.assertGreater(g, 90)
            self.assertGreater(b, 90)

    def test_load_thumbnail_crops_wide_image(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "wide.jpg"
            image = Image.new("RGB", (400, 100), (10, 20, 30))
            image.save(path)
            thumb = mod_thumbs.load_thumbnail(path, 96, 60)
            self.assertEqual(thumb.size, (96, 60))
            self.assertEqual(thumb.getpixel((48, 30)), (10, 20, 30))


if __name__ == "__main__":
    unittest.main()
