"""On-demand, georeferenced STAC COG preview layer for the 2D map.

The raster is sampled once through a public HTTP-range-readable COG. Later map
frames warp this small local overview; panning never repeats remote raster I/O.
An overview/thumbnail JPEG without a geotransform is *never* treated as a
georeferenced layer.
"""
from __future__ import annotations

import io
import math

from PIL import Image

from ..stac_thumbnails import SIZE, _classification_colors, _statistics_bounds, _stretch, _colorize, _asset, _is_cog
from ..stac_asset_access import selected_candidates


def prepare_layer(item: dict, item_url: str, max_side: int = 384, source: str = "auto",
                  auth_headers=None, asset_key: str | None = None,
                  palette: str = "auto", opacity: float = 0.8, band: int = 1):
    """Render a declared COG asset's georeferenced overview, never a thumbnail."""
    if palette not in ("auto", "gray", "red", "viridis", "terrain"):
        raise ValueError("Unsupported raster palette")
    if not isinstance(opacity, (float, int)) or not 0 <= opacity <= 1:
        raise ValueError("Opacity must be between 0 and 1")
    if type(band) is not int or band < 1:
        raise ValueError("Invalid raster band")
    import numpy as np
    import rasterio
    from rasterio.enums import Resampling
    from affine import Affine
    import tempfile
    import os

    if asset_key is None:
        raster_candidates = [entry for entry in selected_candidates(item, item_url, source)
                             if entry["kind"] == "raster" and len(entry["assets"]) == 1]
    else:
        if not isinstance(asset_key, str) or asset_key not in (item.get("assets") or {}):
            return None
        entry = _asset(item, asset_key, item_url)
        raster_candidates = ([{"kind": "raster", "assets": [entry], "render": {}}]
                             if entry and _is_cog(entry[1], entry[2]) else [])
    for entry in raster_candidates:
        name, asset, url = entry["assets"][0]
        if not url.lower().split("?", 1)[0].endswith((".tif", ".tiff")):
            continue
        header_path = None
        try:
            options = dict(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR",
                           GDAL_HTTP_TIMEOUT="8", GDAL_HTTP_CONNECTTIMEOUT="3",
                           GDAL_HTTP_MAX_RETRY="0", VSI_CACHE="FALSE",
                           GDAL_PAM_ENABLED="NO",
                           CPL_VSIL_CURL_AUTHORIZATION_HEADER_ALLOWED_IF_REDIRECT="NO")
            headers = (auth_headers or {}).get(url) or {}
            if headers:
                gdversion = tuple(int(v) for v in rasterio.__gdal_version__.split(".")[:2])
                if gdversion < (3, 10):
                    raise ValueError("Authenticated COG preview requires GDAL >= 3.10")
                authorization = headers.get("Authorization", "")
                if not authorization or any(c in authorization for c in "\r\n"):
                    raise ValueError("Invalid asset header")
                with tempfile.NamedTemporaryFile(mode="w", prefix="tui-stac-header-",
                                                  delete=False, encoding="utf-8") as file:
                    file.write("Authorization: " + authorization + "\n")
                    header_path = file.name
                options["GDAL_HTTP_HEADER_FILE"] = header_path
            with rasterio.Env(**options):
                with rasterio.open("/vsicurl/" + url) as src:
                    if not src.crs or src.count < band:
                        continue
                    if (src.width * src.height > 2_000_000 and
                            (not src.is_tiled or not src.overviews(band))):
                        continue
                    factor = min(1.0, max_side / max(src.width, src.height))
                    width = max(1, round(src.width * factor))
                    height = max(1, round(src.height * factor))
                    bands = [band] if asset_key is not None else ([1, 2, 3] if src.count >= 3 else [1])
                    data = src.read(indexes=bands, out_shape=(len(bands), height, width),
                                    masked=True, resampling=Resampling.average)
                    transform = src.transform * Affine.scale(src.width / width,
                                                             src.height / height)
                    crs = str(src.crs)
            if data.shape[0] >= 3:
                channels = [_stretch(data[i], _statistics_bounds(asset)) for i in range(3)]
                rgb = np.stack(channels, axis=-1)
            else:
                gray = data[0]
                classes = _classification_colors(asset, name) if palette == "auto" else {}
                if classes:
                    rgb = np.zeros((height, width, 3), dtype=np.uint8)
                    raw = np.asarray(gray.astype(np.int32).filled(-99999))
                    for value, color in classes.items():
                        rgb[raw == value] = color
                else:
                    scaled = _stretch(gray, _statistics_bounds(asset))
                    if palette == "red":
                        rgb = np.stack([scaled, scaled // 9, scaled // 9], axis=-1)
                    elif palette in ("viridis", "terrain"):
                        rgb = _colorize(scaled, palette)
                    else:
                        rgb = np.stack([scaled] * 3, axis=-1)
            mask = np.ma.getmaskarray(data)
            valid = np.all(~mask, axis=0).astype(np.uint8) * 255
            rgba = np.dstack((rgb, valid))
            output = io.BytesIO()
            Image.fromarray(rgba).save(output, "PNG")
            return {"png": output.getvalue(), "crs": crs,
                    "transform": tuple(transform)[:6], "item_url": item_url,
                    "source_name": name, "band": band, "palette": palette, "opacity": float(opacity)}
        except (OSError, ValueError, ImportError, RuntimeError):
            continue
        finally:
            if header_path is not None:
                try:
                    os.unlink(header_path)
                except OSError:
                    pass
    return None


def warp_2d(base: Image.Image, layer: dict, center, zoom: float,
            bearing: float, fraction: float = 1.0):
    """Warp a small georeferenced local preview onto the current 2D OSM view."""
    import numpy as np
    from affine import Affine
    from rasterio.enums import Resampling
    from rasterio.warp import reproject

    from ..stac_tiles import mercator
    if not layer or "png" not in layer:
        return Image.new("RGBA", base.size)
    w, h = base.size
    cx, cy = mercator(*center)
    scale = 512 * 2 ** max(-2, min(19, zoom + math.log2(max(0.01, fraction))))
    angle = math.radians(bearing)
    cosine, sine = math.cos(angle), math.sin(angle)
    world = 40075016.68557849
    a = world * cosine / scale
    b = -world * sine / scale
    d = -world * sine / scale
    e = -world * cosine / scale
    x0 = world * (cx - .5) - a * w / 2 - b * h / 2
    y0 = world * (.5 - cy) - d * w / 2 - e * h / 2
    target = Affine(a, b, x0, d, e, y0)

    with Image.open(io.BytesIO(layer["png"])) as im:
        source = np.asarray(im.convert("RGBA")).copy()
    output = np.zeros((h, w, 4), dtype=np.uint8)
    source_affine = Affine(*layer["transform"])
    for channel in range(4):
        reproject(source=source[:, :, channel],
                  destination=output[:, :, channel],
                  src_transform=source_affine, src_crs=layer["crs"],
                  dst_transform=target, dst_crs="EPSG:3857",
                  src_nodata=None, dst_nodata=0,
                  resampling=Resampling.nearest if channel == 3 else Resampling.bilinear,
                  num_threads=1)
    return Image.fromarray(output, "RGBA")


def compose_layers(base, overlays, position="below", opacity=1.0):
    """Composite cached local band images in bottom-to-top order."""
    result = Image.new("RGBA", base.size, "#263d50")
    def add(image, alpha):
        rgba = image.convert("RGBA")
        if alpha != 1:
            rgba.putalpha(rgba.getchannel("A").point(lambda x: round(x * alpha)))
        result.alpha_composite(rgba)
    if position == "below":
        add(base, opacity)
    for image, alpha in overlays:
        add(image, alpha)
    if position == "above":
        add(base, opacity)
    rgb = result.convert("RGB")
    rgb.info.update(base.info)
    return rgb


def composite_2d(base, layer, center, zoom, bearing, fraction=1.0, opacity=0.8):
    if not layer or "png" not in layer:
        return base
    return compose_layers(base, [(warp_2d(base, layer, center, zoom, bearing, fraction), opacity)])


def terrain_texture(layer):
    """Warp the local overview to a north-up Web Mercator image source."""
    import base64
    import numpy as np
    from affine import Affine
    from rasterio.transform import array_bounds
    from rasterio.warp import calculate_default_transform, reproject, transform
    from rasterio.enums import Resampling
    with Image.open(io.BytesIO(layer["png"])) as im:
        source = np.asarray(im.convert("RGBA"))
    h, w = source.shape[:2]
    affine = Affine(*layer["transform"])
    bounds = array_bounds(h, w, affine)
    target, width, height = calculate_default_transform(
        layer["crs"], "EPSG:3857", w, h, *bounds)
    scale = max(1, width / 768, height / 768)
    target = target * Affine.scale(scale)
    width, height = max(1, math.ceil(width / scale)), max(1, math.ceil(height / scale))
    output = np.zeros((height, width, 4), dtype=np.uint8)
    for channel in range(4):
        reproject(source[:,:,channel], output[:,:,channel],
                  src_transform=affine, src_crs=layer["crs"],
                  dst_transform=target, dst_crs="EPSG:3857",
                  resampling=Resampling.nearest if channel == 3 else Resampling.bilinear)
    corners = [target * p for p in [(0,0),(width,0),(width,height),(0,height)]]
    lon, lat = transform("EPSG:3857", "EPSG:4326",
                         [p[0] for p in corners], [p[1] for p in corners])
    buf = io.BytesIO()
    Image.fromarray(output).save(buf, format="PNG")
    return {"url": "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode(),
            "coordinates": list(map(list, zip(lon, lat)))}
