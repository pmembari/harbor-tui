"""GeoKit-inspired color rendering for Rich/Textual.

Color stops, percentile stretching, and nodata rules are adapted from
pmembari/GeoKit (MIT license), media/viewer.js.
Only rendering logic is ported; no VS Code, browser, or geotiff.js runtime.
"""
from __future__ import annotations

import math

COLORMAPS = {"viridis":((68,1,84),(72,40,120),(62,74,137),(49,104,142),(38,130,142),(31,158,137),(53,183,121),(109,205,89),(180,222,44),(253,231,37)),"plasma":((13,8,135),(75,3,161),(125,3,168),(168,34,150),(203,70,121),(229,107,93),(248,148,65),(253,195,40),(240,249,33)),"inferno":((0,0,4),(31,12,72),(85,15,109),(136,34,106),(186,54,85),(227,89,51),(249,140,10),(249,201,50),(252,255,164)),"magma":((0,0,4),(28,16,68),(79,18,123),(129,37,129),(181,54,122),(229,80,100),(251,135,97),(254,194,135),(252,253,191)),"grayscale":((0,0,0),(255,255,255)),"jet":((0,0,127),(0,0,255),(0,127,255),(0,255,255),(127,255,127),(255,255,0),(255,127,0),(255,0,0),(127,0,0)),"terrain":((51,51,153),(68,119,170),(85,153,136),(119,170,102),(153,187,85),(187,204,102),(221,221,136),(238,238,187),(255,255,255)),"coolwarm":((59,76,192),(98,130,234),(141,176,254),(184,208,249),(221,221,221),(245,196,173),(244,154,123),(222,96,77),(180,4,38))}
PALETTE_NAMES = tuple(COLORMAPS)
DEFAULT_COLORMAP = "viridis"
DEFAULT_STRETCH = 2


def display_range(values, percent=DEFAULT_STRETCH):
    """GeoKit-style percentile stretch over finite unmasked samples."""
    import numpy as np
    raw = np.ma.asarray(values)
    good = np.asarray(raw.compressed(), dtype="float64")
    good = good[np.isfinite(good)]
    if not good.size:
        return (0., 1.), (0., 0.), 0
    good.sort()
    percent = min(10., max(0., float(percent)))
    lo = float(good[min(good.size - 1, int(good.size * percent / 100))])
    hi = float(good[min(good.size - 1, int(good.size * (100 - percent) / 100))])
    minimum, maximum = float(good[0]), float(good[-1])
    if not math.isfinite(lo) or not math.isfinite(hi):
        lo, hi = 0., 1.
    if lo == hi:
        lo, hi = lo - .5, hi + .5
    return (lo, hi), (minimum, maximum), int(good.size)


def rgb(value, minimum, maximum, colormap=DEFAULT_COLORMAP):
    """Linearly interpolate GeoKit's original colormap stops."""
    stops = COLORMAPS.get(colormap, COLORMAPS[DEFAULT_COLORMAP])
    t = max(0., min(1., (float(value) - minimum) / (maximum - minimum)))
    position = t * (len(stops) - 1)
    left = int(position)
    right = min(left + 1, len(stops) - 1)
    part = position - left
    return tuple(round(stops[left][i] * (1-part) + stops[right][i] * part) for i in range(3))


def hex_color(value, minimum, maximum, colormap=DEFAULT_COLORMAP):
    return "#%02x%02x%02x" % rgb(value, minimum, maximum, colormap)


def pixel_image(values, colormap=DEFAULT_COLORMAP, stretch=DEFAULT_STRETCH):
    import numpy as np
    from PIL import Image
    data = np.ma.masked_invalid(np.ma.asarray(values, dtype="float64"))
    (lo, hi), _, _ = display_range(data, stretch)
    lut = np.array([rgb(i, 0, 255, colormap) for i in range(256)], dtype=np.uint8)
    indices = np.clip((data.filled(lo)-lo)/(hi-lo)*255, 0, 255).astype(np.uint8)
    pixels = lut[indices]
    pixels[np.ma.getmaskarray(data)] = (16, 21, 28)
    return Image.fromarray(pixels)


def render(values, colormap=DEFAULT_COLORMAP, stretch=DEFAULT_STRETCH, *, native=False):
    """Build two-row-per-cell terminal color preview from sampled pixels."""
    import numpy as np
    from rich.text import Text

    data = np.ma.masked_invalid(np.ma.asarray(values, dtype="float64"))
    if data.ndim != 2 or data.shape[0] % 2:
        raise ValueError("Raster preview requires a 2D array with even row count")
    (lo, hi), (minimum, maximum), valid = display_range(data, stretch)
    if native:
        coverage = valid / data.size * 100 if data.size else 0
        legend = Text(f"{colormap.title()} | {stretch:g}% stretch | {lo:g} to {hi:g}")
        return Text(""), legend, {"min": minimum, "max": maximum, "display_min": lo, "display_max": hi, "valid": valid, "coverage": round(coverage, 1)}
    colors = np.empty(data.shape, dtype=object)
    mask = np.ma.getmaskarray(data)
    colors[mask] = "#10151c"
    for y, x in zip(*np.where(~mask)):
        colors[y, x] = hex_color(data[y, x], lo, hi, colormap)
    image = Text(no_wrap=True, overflow="crop")
    for y in range(0, data.shape[0], 2):
        for x in range(data.shape[1]):
            image.append("▀", style=f"{colors[y,x]} on {colors[y+1,x]}")
        image.append("\n")
    legend = Text(f"{colormap.title()} | {stretch:g}% stretch | {lo:g} to {hi:g}  ")
    for index in range(33):
        value = lo + (hi-lo) * index / 32
        legend.append(" ", style="on " + hex_color(value, lo, hi, colormap))
    coverage = valid / data.size * 100 if data.size else 0
    return image, legend, {"min": minimum, "max": maximum, "display_min": lo, "display_max": hi, "valid": valid, "coverage": round(coverage, 1)}
