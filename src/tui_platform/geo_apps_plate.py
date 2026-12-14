"""Subtle, noninteractive geospatial plate for the Apps launcher.

A terminal-native cartographic texture avoids image downloads or a graphics
overlay that might intercept icon clicks. The icon grid renders above it.
"""
from __future__ import annotations

import math

from rich.text import Text
from textual.widgets import Static


class GeoAppsPlate(Static):
    DEFAULT_CSS = """
    GeoAppsPlate {
        dock: top;
        width: 100%;
        height: 100%;
        layer: cartography;
        background: #0b1420;
        color: #1d3442;
    }
    """

    def render(self) -> Text:
        width = max(0, min(self.size.width, 240))
        height = max(0, min(self.size.height, 100))
        if not width or not height:
            return Text("")
        output = Text(no_wrap=True, overflow="crop")
        for y in range(height):
            for x in range(width):
                # Gentle, deterministic pseudo-isolines, geographic graticule
                # and scattered map vertices. Keep contrast low behind labels.
                relief = (math.sin(x * 0.078 + math.sin(y * .095) * 1.5)
                          + .65 * math.cos(y * .145 + x * .027)
                          + .38 * math.sin((x + y) * .054))
                isoline = abs(relief * 4 - round(relief * 4)) < .07
                graticule = (x % 28 == 0 or y % 13 == 0)
                if isoline:
                    output.append("·", style="#2d5360")
                elif graticule:
                    output.append("·", style="#19313e")
                else:
                    output.append(" ", style="#0b1420")
            if y + 1 < height:
                output.append("\n")
        return output
