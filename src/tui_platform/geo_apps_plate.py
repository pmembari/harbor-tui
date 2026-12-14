"""Full-color background painting for the Apps gallery.

The image is drawn as the scrolling surface's own content, not an extra
layout child. This prevents the wallpaper from pushing app icons off-screen.
The half-block fallback reproduces the source image's actual colors; it is
not a synthetic dotted or contour texture.
"""
from __future__ import annotations

import os
from pathlib import Path

from PIL import Image, ImageOps
from rich.text import Text
from rich.style import Style
from textual.containers import VerticalScroll


def wallpaper_path():
    name = os.environ.get("TUI_APPS_BACKGROUND")
    if name:
        path = Path(name).expanduser()
        return path if path.is_file() else None
    for base in (Path.cwd(), Path(__file__).resolve().parents[2]):
        path = base / "assets" / "apps-background.webp"
        if path.is_file():
            return path
    return None


class GeoAppsScroll(VerticalScroll):
    """Render the user's exact image behind transparent, clickable icon tiles."""

    DEFAULT_CSS = """
    GeoAppsScroll {
        height: 1fr;
        min-height: 8;
        overflow-x: hidden;
        overflow-y: auto;
        background: #071516;
    }
    """

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._background_key = None
        self._background_visual = None

    def render(self):
        path = wallpaper_path()
        width = min(max(self.size.width, 0), 300)
        height = min(max(self.size.height, 0), 120)
        if path is None or width == 0 or height == 0:
            return Text("")
        try:
            state = (str(path), path.stat().st_mtime_ns, width, height)
            if state == self._background_key:
                return self._background_visual
            with Image.open(path) as source:
                image = ImageOps.fit(source.convert("RGB"), (width, height * 2),
                                    method=Image.Resampling.LANCZOS)
            pixels = image.load()
            visual = Text(no_wrap=True, overflow="crop")
            for y in range(height):
                for x in range(width):
                    top = pixels[x, y * 2]
                    bottom = pixels[x, y * 2 + 1]
                    visual.append("▀", style=Style(color=f"rgb({top[0]},{top[1]},{top[2]})",
                                                   bgcolor=f"rgb({bottom[0]},{bottom[1]},{bottom[2]})"))
                if y + 1 < height:
                    visual.append("\n")
            self._background_key = state
            self._background_visual = visual
            return visual
        except (OSError, ValueError):
            return Text("")
