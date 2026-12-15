"""Safe icon lookup and small PNG thumbnails for installed desktop apps.

The host exports only a resized PNG, never filesystem paths or commands, to Docker.
"""
from __future__ import annotations

import base64
import io
import os
from pathlib import Path

from functools import lru_cache

from PIL import Image, ImageDraw, ImageFilter, ImageFont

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
        # Original Croft-inspired amber C mark instead of the VS Code ribbon.
        draw.arc((12, 9, 53, 55), 48, 312, fill="#f3a05f", width=9)
        draw.arc((18, 15, 47, 49), 48, 312, fill="#ffe1a8", width=3)
        draw.rounded_rectangle((41, 12, 53, 22), radius=3, fill="#f3a05f")
        draw.rounded_rectangle((41, 42, 53, 52), radius=3, fill="#f3a05f")
    else:
        letters = "".join(word[:1] for word in name.split()[:2]).upper() or "A"
        draw.text((32, 32), letters, anchor="mm", fill="#d8eff7",
                  stroke_width=1, stroke_fill="#317187",
                  font=ImageFont.load_default(size=26))
    return normalize_icon(image)


def vscode_tui_artwork():
    """Recognizable blue VS Code ribbon with a terminal glyph.

    Draw locally to work in Kitty, offline installations, and Docker without
    downloading/embedding desktop VS Code assets.
    """
    image = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.polygon([(10, 14), (17, 8), (31, 23), (46, 8), (56, 13),
                  (56, 51), (46, 56), (31, 41), (17, 56), (10, 50),
                  (25, 32)], fill="#1e9be9")
    draw.polygon([(46, 8), (56, 13), (56, 51), (46, 56)], fill="#0877bf")
    draw.polygon([(17, 8), (31, 23), (25, 29), (10, 14)], fill="#4ab7f7")
    draw.polygon([(10, 50), (25, 35), (31, 41), (17, 56)], fill="#4ab7f7")
    draw.polygon([(46, 16), (46, 48), (32, 32)], fill="#0877bf")
    # Terminal badge identifies this as the terminal port, not desktop VS Code.
    draw.rounded_rectangle((29, 38, 63, 61), radius=5,
                           fill="#10242c", outline="#67d8e9", width=2)
    draw.line([(35, 44), (40, 49), (35, 54)], fill="#8feaff", width=2)
    draw.line([(44, 54), (54, 54)], fill="#8feaff", width=2)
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
    if item.get("id") == "__vscode_tui__":
        return vscode_tui_artwork()
    if item.get("id") == "__code_space__":
        return placeholder("Croft", code_space=True)
    return placeholder(str(item.get("name", "App")))


def make_launcher_tile(artwork, *, size=ICON_SIZE):
    """Render a compact emerald-glass tile around original application art.

    All layers are RGBA: soft shadow, beveled rounded-square glass, subtle
    emerald edge light and untouched application artwork. No icon distortion.
    """
    size = int(size)
    if size < 48:
        raise ValueError("Launcher tiles must be at least 48 pixels")
    canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    left = round(size * .13)
    top = round(size * .08)
    right = size - left - 1
    bottom = round(size * .86)
    radius = round(size * .20)
    rect = (left, top, right, bottom)

    # Shadow stays inside the transparent output, so the real geospatial
    # wallpaper remains visible beneath and around the launcher tile.
    shadow = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(shadow)
    d.rounded_rectangle((left + 2, top + 8, right + 3, bottom + 10),
                        radius=radius, fill=(0, 0, 0, 166))
    canvas.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(size * .055)))

    # Real per-row gradient adds depth rather than flat opaque rectangles.
    mask = Image.new("L", canvas.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle(rect, radius=radius, fill=255)
    color = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    px = color.load()
    for y in range(top, bottom + 1):
        fraction = (y - top) / max(1, bottom - top)
        for x in range(left, right + 1):
            # A very faint diagonal reflection; no bright highlight obscures
            # application identity or creates a misleading active status.
            shine = max(0, 1 - abs((x - left) / max(1, right-left) - .18) * 2)
            px[x, y] = (
                int(12 + 9 * (1-fraction) + 3 * shine),
                int(40 + 25 * (1-fraction) + 5 * shine),
                int(43 + 22 * (1-fraction) + 5 * shine),
                255,
            )
    color.putalpha(mask)
    canvas.alpha_composite(color)

    edges = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(edges)
    draw.rounded_rectangle(rect, radius=radius,
                           outline=(48, 168, 146, 136), width=max(1, size // 95))
    draw.arc((left+3, top+3, right-3, bottom-3), 195, 335,
             fill=(143, 240, 216, 112), width=max(1, size // 95))
    canvas.alpha_composite(edges)

    original = normalize_icon(artwork, target=size, content_fraction=.62)
    canvas.alpha_composite(original, (0, -round(size * .025)))
    return canvas


def launcher_image_for_app(item):
    """Use the same polished icon for native Kitty and Chromium output."""
    return make_launcher_tile(image_for_app(item))
