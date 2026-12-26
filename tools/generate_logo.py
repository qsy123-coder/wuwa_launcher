"""Generate the launcher logo assets (assets/logo.png + assets/app.ico).

The mark follows the launcher's flat Swiss style: a square white tile with a
black keyline, a heavy black W monogram and one yellow accent block.  Run with
Python 3.12 + Pillow whenever the logo needs to be regenerated::

    py -3.12 tools/generate_logo.py
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "assets"
FONT_CANDIDATES = (
    r"C:\Windows\Fonts\ariblk.ttf",
    r"C:\Windows\Fonts\seguibl.ttf",
    r"C:\Windows\Fonts\arialbd.ttf",
)
ICO_SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)

BLACK = (0, 0, 0, 255)
WHITE = (255, 255, 255, 255)
YELLOW = (255, 204, 0, 255)


def _font(size: int) -> ImageFont.FreeTypeFont:
    for candidate in FONT_CANDIDATES:
        path = Path(candidate)
        if path.is_file():
            return ImageFont.truetype(str(path), size)
    return ImageFont.load_default()


def render_logo(size: int = 512) -> Image.Image:
    image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    scale = size / 512.0
    border = max(2, round(24 * scale))
    margin = round(20 * scale)
    draw.rectangle(
        (margin, margin, size - margin, size - margin),
        fill=WHITE,
        outline=BLACK,
        width=border,
    )
    # Highlight block in the top-right corner balances the wide W.
    draw.rectangle(
        (
            round(374 * scale),
            round(68 * scale),
            round(450 * scale),
            round(144 * scale),
        ),
        fill=YELLOW,
    )
    font = _font(round(310 * scale))
    draw.text(
        (round(246 * scale), round(268 * scale)),
        "W",
        font=font,
        fill=BLACK,
        anchor="mm",
    )
    return image


def main() -> int:
    ASSETS.mkdir(parents=True, exist_ok=True)
    master = render_logo(512)
    png = ASSETS / "logo.png"
    master.save(png)
    ico = ASSETS / "app.ico"
    master.save(ico, format="ICO", sizes=[(s, s) for s in ICO_SIZES])
    print(f"wrote {png} ({png.stat().st_size} bytes)")
    print(f"wrote {ico} ({ico.stat().st_size} bytes, {len(ICO_SIZES)} sizes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
