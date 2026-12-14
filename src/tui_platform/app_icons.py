"""Safe icon lookup and small PNG thumbnails for installed desktop apps.

The host exports only a resized PNG, never filesystem paths or commands, to Docker.
"""
from __future__ import annotations

import base64
import io
import os
from pathlib import Path
import subprocess

from PIL import Image, ImageDraw, ImageFont

ICON_SIZE = 64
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
        for size in ("64x64", "96x96", "128x128", "48x48", "scalable", "256x256", "32x32"):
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
                image.thumbnail((ICON_SIZE, ICON_SIZE), Image.Resampling.LANCZOS)
                output = Image.new("RGBA", (ICON_SIZE, ICON_SIZE), (0, 0, 0, 0))
                output.alpha_composite(image.convert("RGBA"),
                                       ((ICON_SIZE - image.width) // 2,
                                        (ICON_SIZE - image.height) // 2))
                return output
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


def placeholder(name, *, code_space=False):
    image = Image.new("RGBA", (ICON_SIZE, ICON_SIZE), "#1765a6" if code_space else "#263f59")
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((2, 2, 61, 61), radius=13,
                           outline="#55cce9" if code_space else "#526e81", width=2)
    if code_space:
        draw.line([(32, 13), (13, 30), (32, 49)], fill="#e1faff", width=7, joint="curve")
        draw.line([(34, 14), (52, 22), (52, 43), (34, 50)], fill="#8be7fa", width=5, joint="curve")
    else:
        letters = "".join(word[:1] for word in name.split()[:2]).upper() or "A"
        draw.text((32, 32), letters, anchor="mm", fill="#edfaff",
                  font=ImageFont.load_default(size=24))
    return image


def image_for_app(item):
    encoded = item.get("icon_png", "")
    if isinstance(encoded, str) and 0 < len(encoded) < 100_000:
        try:
            raw = base64.b64decode(encoded, validate=True)
            with Image.open(io.BytesIO(raw)) as im:
                im.load()
                if im.width <= 128 and im.height <= 128:
                    return im.convert("RGBA").resize((ICON_SIZE, ICON_SIZE))
        except (ValueError, OSError, Image.DecompressionBombError):
            pass
    if item.get("id") == "__code_space__":
        return placeholder("Code Space", code_space=True)
    return placeholder(str(item.get("name", "App")))
