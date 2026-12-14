"""Safe icon lookup and small PNG thumbnails for installed desktop apps.

The host exports only a resized PNG, never filesystem paths or commands, to Docker.
"""
from __future__ import annotations

import base64
import io
import os
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ICON_SIZE = 160
MAX_ICON_BYTES = 400_000


def icon_candidates(icon, home=None):
    if not isinstance(icon, str) or not icon or len(icon) > 250:
        return
    root = Path.home() if home is None else Path(home)
    if os.path.isabs(icon):
        yield Path(icon)
        return
    names = [icon] if Path(icon).suffix.lower() in (".png", ".svg", ".xpm") else [
        icon + ext for ext in (".png", ".svg", ".xpm")]
    dirs = [
        root / ".local/share/icons/hicolor",
        Path("/usr/share/icons/hicolor"),
        Path("/usr/share/icons/Adwaita"),
        Path("/usr/share/icons/Yaru"),
    ]
    for base in dirs:
        for size in ("scalable", "256x256", "128x128", "96x96", "64x64", "48x48", "32x32"):
            for name in names:
                yield base / size / "apps" / name
                yield base / size / "categories" / name
    for base in (Path("/usr/share/pixmaps"), Path("/usr/local/share/pixmaps"),
                 Path("/var/lib/snapd/desktop/icons")):
        for name in names:
            yield base / name


def _read_icon(path):
    try:
        if not path.is_file() or path.stat().st_size > MAX_ICON_BYTES:
            return None
        if path.suffix.casefold() == ".svg":
            # Use an optional host renderer only; never process SVG in Docker.
            try:
                import cairosvg
                data = cairosvg.svg2png(url=str(path), output_width=ICON_SIZE,
                                        output_height=ICON_SIZE)
            except (ImportError, OSError, ValueError):
                return None
            stream = io.BytesIO(data)
        else:
            stream = path.open("rb")
        with stream:
            with Image.open(stream) as image:
                image.load()
                # Normalize before exporting the host snapshot so native
                # Kitty and the Docker catalog share the exact same geometry.
                return normalize_icon(image)
    except (OSError, ValueError, Image.DecompressionBombError):
        return None


def icon_thumbnail(icon, home=None):
    for candidate in icon_candidates(icon, home):
        image = _read_icon(candidate)
        if image is not None:
            buffer = io.BytesIO()
            image.save(buffer, format="PNG", optimize=True)
            data = buffer.getvalue()
            return base64.b64encode(data).decode("ascii") if len(data) < 70_000 else ""
    return ""


def normalize_icon(image, *, target=ICON_SIZE, content_fraction=0.76):
    """Equalize visual icon size without introducing colored tile backgrounds.

    Crop only transparent padding; preserve nontransparent silhouettes and
    aspect ratios. The original source cannot gain details it never had.
    """
    image = image.convert("RGBA")
    alpha = image.getchannel("A")
    bounds = alpha.point(lambda value: 255 if value > 8 else 0).getbbox()
    output = Image.new("RGBA", (target, target), (0, 0, 0, 0))
    if not bounds:
        return output
    cropped = image.crop(bounds)
    extent = max(1, round(target * content_fraction))
    # thumbnail() only *shrinks*. Small SVG marks and low-resolution desktop
    # icons must also be enlarged or they render much smaller than other apps.
    scale = min(extent / cropped.width, extent / cropped.height)
    width = max(1, min(extent, round(cropped.width * scale)))
    height = max(1, min(extent, round(cropped.height * scale)))
    if cropped.size != (width, height):
        cropped = cropped.resize((width, height), Image.Resampling.LANCZOS)
    output.alpha_composite(
        cropped, ((target - cropped.width) // 2, (target - cropped.height) // 2))
    return output


def placeholder(name, *, code_space=False):
    # Draw the glyph on a logical 64px canvas, then normalize and upscale.
    # Previous code drew a 64px icon on a 160px canvas, making it tiny.
    image = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    if code_space:
        draw.polygon([(34, 9), (57, 17), (57, 47), (34, 55),
                      (34, 43), (46, 37), (46, 27), (34, 21)],
                     fill="#28a8e8")
        draw.line([(31, 14), (11, 32), (31, 50)], fill="#b9eeff", width=8,
                  joint="curve")
        draw.line([(46, 18), (46, 46)], fill="#8de1ff", width=5)
    else:
        letters = "".join(word[:1] for word in name.split()[:2]).upper() or "A"
        draw.text((32, 32), letters, anchor="mm", fill="#d8eff7",
                  stroke_width=1, stroke_fill="#317187",
                  font=ImageFont.load_default(size=26))
    return normalize_icon(image)


def image_for_app(item):
    encoded = item.get("icon_png", "")
    if isinstance(encoded, str) and 0 < len(encoded) < 100_000:
        try:
            raw = base64.b64decode(encoded, validate=True)
            with Image.open(io.BytesIO(raw)) as im:
                im.load()
                if im.width <= 256 and im.height <= 256:
                    return normalize_icon(im)
        except (ValueError, OSError, Image.DecompressionBombError):
            pass
    if item.get("id") == "__code_space__":
        return placeholder("Code Space", code_space=True)
    return placeholder(str(item.get("name", "App")))
