"""Presentation-only map frame planning, independent from Textual and Chromium."""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import blake2b
from PIL import Image

PREVIEW_RATIO = .60
SETTLE_SECONDS = .20


@dataclass(frozen=True)
class MapTile:
    key: tuple[int, int]
    pixels: bytes
    width: int
    height: int
    cols: int
    rows: int
    digest: bytes


def plan_tiles(image, geometry, previous, tile_cols=24, tile_rows=12):
    """Build changed tiles at the source quality, preserving cell geometry.

    Pixel dimensions per cell are integral to avoid fractional tile seams.
    A preview is smaller *on the wire*, but occupies the same terminal cells.
    Digests include pixel dimensions, so a final frame always replaces preview
    tiles when their native resolution differs.
    """
    _, _, cols, rows, cw, ch = geometry
    ratio = PREVIEW_RATIO if image.info.get("map_preview") else 1.
    px = max(1, min(cw, round(cw * ratio), round(image.width / cols)))
    py = max(1, min(ch, round(ch * ratio), round(image.height / rows)))
    size = cols * px, rows * py
    if image.size != size:
        image = image.resize(size, Image.Resampling.BILINEAR)
    image = image.convert("RGBA")
    changed, digests = [], {}
    for y in range(0, rows, tile_rows):
        for x in range(0, cols, tile_cols):
            nc, nr = min(tile_cols, cols-x), min(tile_rows, rows-y)
            w, h = nc*px, nr*py
            key = x//tile_cols, y//tile_rows
            pixels = image.crop((x*px, y*py, x*px+w, y*py+h)).tobytes()
            digest = blake2b(pixels, digest_size=16)
            digest.update(w.to_bytes(4, "little") + h.to_bytes(4, "little"))
            value = digest.digest()
            digests[key] = value
            if previous.get(key) != value:
                changed.append(MapTile(key, pixels, w, h, nc, nr, value))
    return changed, digests


def presentation_image(image, viewport, preview):
    """Keep overlays and hit tests in full viewport pixels, not GPU pixels."""
    if not viewport or len(viewport) != 2 or min(viewport) < 1:
        viewport = image.size
    viewport = tuple(map(int, viewport))
    if image.size != viewport:
        result = image.resize(tuple(viewport), Image.Resampling.BILINEAR)
        result.info = image.info.copy()
    else:
        result = image
    result.info["map_preview"] = bool(preview)
    return result
