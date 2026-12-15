"""Independent, bounded STAC thumbnail generation.

Uses public STAC asset URLs and published metadata. Never copies, imports or
depends on render-me. Remote GeoTIFFs require optional rasterio and are sampled
through GDAL's HTTP range reader rather than downloaded in full.
"""
from __future__ import annotations

import ast
import asyncio
import base64
import hashlib
import io
import ipaddress
import json
import math
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import httpx
from PIL import Image, ImageOps, UnidentifiedImageError

SIZE = 96
MAX_IMAGE_BYTES = 2 * 1024 * 1024
CACHE_AGE = 7 * 86400
_POOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix="stac-preview")
_ROOT = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "tui-platform" / "thumbnails"
_SAFE_EXT = (".tif", ".tiff")
_PREVIEW_KEYS = ("thumbnail", "overview", "preview", "quicklook", "browse")
_IMAGE_EXT = (".png", ".jpg", ".jpeg", ".webp")
_IMAGE_TYPES = ("image/jpeg", "image/png", "image/webp")
_COG_TYPES = ("image/tiff", "image/geotiff", "application/geotiff")
_RGB_NAMES = (("red", "green", "blue"), ("B04", "B03", "B02"))
_SCL_COLORS = {
    0: "#000000", 1: "#ff0004", 2: "#2f2f2f", 3: "#643200",
    4: "#00a000", 5: "#ffe65b", 6: "#0000ff", 7: "#808080",
    8: "#c0c0c0", 9: "#ffffff", 10: "#a6e2ff", 11: "#ff96ff",
}


def public_url(base: str, href: str) -> str | None:
    """Reject local/non-HTTP destinations and credential-bearing references."""
    if not isinstance(href, str) or not href.strip():
        return None
    try:
        url = urljoin(base, href.strip())
        parts = urlsplit(url)
        host = (parts.hostname or "").lower().rstrip(".")
        if parts.scheme not in ("http", "https") or not host:
            return None
        if parts.username is not None or parts.password is not None:
            return None
        if host in ("localhost", "localhost.localdomain") or host.endswith(
            (".local", ".internal", ".localhost", ".test")
        ):
            return None
        try:
            if not ipaddress.ip_address(host).is_global:
                return None
        except ValueError:
            pass
        if len(url) > 4096 or parts.port not in (None, 80, 443):
            return None
        return url
    except (ValueError, UnicodeError):
        return None


def _is_image(asset: dict, url: str) -> bool:
    media = str(asset.get("type") or "").lower().split(";")[0]
    return media in _IMAGE_TYPES or urlsplit(url).path.lower().endswith(_IMAGE_EXT)


def _is_cog(asset: dict, url: str) -> bool:
    media = str(asset.get("type") or "").lower().split(";")[0]
    return (media in _COG_TYPES or urlsplit(url).path.lower().endswith(_SAFE_EXT))


def _asset(item: dict, key: str, base: str):
    info = (item.get("assets") or {}).get(key)
    if not isinstance(info, dict):
        return None
    url = public_url(base, info.get("href"))
    return (key, info, url) if url else None


def render_specs(item: dict) -> list[dict]:
    """Read published STAC Render Extension choices, without executing expressions."""
    sources = (item.get("properties") or {}, item)
    specs = []
    for source in sources:
        available = source.get("renders")
        if not isinstance(available, dict):
            continue
        for name, spec in available.items():
            if not isinstance(spec, dict):
                continue
            keys = spec.get("assets")
            if not isinstance(keys, list) or not 1 <= len(keys) <= 3:
                continue
            if not all(isinstance(k, str) and k in (item.get("assets") or {}) for k in keys):
                continue
            specs.append({"name": str(name), "assets": keys,
                          "rescale": spec.get("rescale"),
                          "colormap": spec.get("colormap"),
                          "colormap_name": spec.get("colormap_name"),
                          "expression": spec.get("expression")})
    specs.sort(key=lambda s: (not any(word in s["name"].lower() for word in
                     ("true", "natural", "visual", "rgb", "default")), s["name"]))
    return specs


def candidates(item: dict, base: str) -> list[dict]:
    """Prioritized preview paths. Only declared assets/links are accepted."""
    assets = item.get("assets") or {}
    options = []
    seen = set()

    def add(kind, keys, spec=None):
        keys = list(keys)
        resolved = [_asset(item, name, base) for name in keys]
        if not resolved or any(entry is None for entry in resolved):
            return
        if kind == "raster" and any(not _is_cog(data, url) for _, data, url in resolved):
            return
        identity = (kind, tuple(url for _, _, url in resolved))
        if identity not in seen:
            seen.add(identity)
            options.append({"kind": kind, "assets": resolved, "render": spec or {}})

    for name, info in assets.items():
        if not isinstance(info, dict):
            continue
        role_names = {str(role).lower() for role in info.get("roles") or []}
        if (str(name).lower() in _PREVIEW_KEYS or
                bool(role_names.intersection({"thumbnail", "overview"}))):
            entry = _asset(item, name, base)
            if entry and _is_image(info, entry[2]):
                add("image", [name])

    for link in item.get("links") or []:
        if not isinstance(link, dict) or str(link.get("rel", "")).lower() not in ("thumbnail", "preview", "overview"):
            continue
        url = public_url(base, link.get("href"))
        if url and _is_image(link, url) and ("image", (url,)) not in seen:
            seen.add(("image", (url,)))
            options.append({"kind": "image", "assets": [("link", link, url)], "render": {}})

    if "visual" in assets:
        visual = _asset(item, "visual", base)
        if visual and _is_image(visual[1], visual[2]):
            add("image", ["visual"])
        add("raster", ["visual"])
    for spec in render_specs(item):
        add("raster", spec["assets"], spec)
    for names in _RGB_NAMES:
        if all(name in assets for name in names):
            add("raster", names)
    for name in ("scl", "classification", "data", "red", "B04"):
        if name in assets:
            add("raster", [name])
    # Other declared public raster assets may be legitimate single-band data.
    for name in assets:
        add("raster", [name])
    return options


def _fetch_image(url: str, headers=None) -> bytes | None:
    try:
        with httpx.Client(timeout=httpx.Timeout(6, connect=3), follow_redirects=False,
                          trust_env=False) as client:
            with client.stream("GET", url, headers={"Accept": "image/webp,image/png,image/jpeg", **(headers or {})}) as response:
                if response.status_code != 200:
                    return None
                declared = response.headers.get("content-length")
                if declared and int(declared) > MAX_IMAGE_BYTES:
                    return None
                mime = response.headers.get("content-type", "").split(";")[0].lower()
                if mime not in _IMAGE_TYPES and not urlsplit(url).path.lower().endswith(_IMAGE_EXT):
                    return None
                result = bytearray()
                for chunk in response.iter_bytes():
                    result.extend(chunk)
                    if len(result) > MAX_IMAGE_BYTES:
                        return None
                return bytes(result)
    except (httpx.HTTPError, ValueError):
        return None


def _thumb_png(im: Image.Image) -> bytes:
    im = ImageOps.exif_transpose(im)
    im.thumbnail((SIZE, SIZE), Image.Resampling.BILINEAR)
    canvas = Image.new("RGB", (SIZE, SIZE), "#263943")
    if im.mode == "RGBA":
        canvas.paste(im, ((SIZE - im.width) // 2, (SIZE - im.height) // 2), im)
    else:
        canvas.paste(im.convert("RGB"), ((SIZE - im.width) // 2, (SIZE - im.height) // 2))
    output = io.BytesIO()
    canvas.save(output, format="PNG", optimize=True)
    return output.getvalue()


def _decode_image(content: bytes) -> bytes | None:
    try:
        with Image.open(io.BytesIO(content)) as im:
            if im.width * im.height > 20_000_000:
                return None
            im.draft("RGB", (SIZE, SIZE))
            return _thumb_png(im)
    except (OSError, ValueError, UnidentifiedImageError, Image.DecompressionBombError):
        return None


def _raster_sample(url: str, headers=None):
    """Read a small COG overview with bounded HTTP ranges and scoped headers."""
    import tempfile
    import numpy as np
    import rasterio
    from rasterio.enums import Resampling

    if not urlsplit(url).path.lower().endswith(_SAFE_EXT):
        return None
    headers = headers or {}
    options = dict(
        GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR",
        GDAL_HTTP_MAX_RETRY="0",
        GDAL_HTTP_TIMEOUT="8",
        GDAL_HTTP_CONNECTTIMEOUT="3",
        VSI_CACHE="FALSE",
        GDAL_PAM_ENABLED="NO",
        CPL_VSIL_CURL_ALLOWED_EXTENSIONS=".tif,.tiff",
        CPL_VSIL_CURL_AUTHORIZATION_HEADER_ALLOWED_IF_REDIRECT="NO",
    )
    header_path = None
    try:
        if headers:
            # Older GDAL versions can forward Authorization on cross-host
            # redirects. Do not send secrets through those versions.
            version = tuple(int(v) for v in rasterio.__gdal_version__.split(".")[:2])
            if version < (3, 10):
                raise ValueError("Authenticated COG preview requires GDAL >= 3.10")
            authorization = headers.get("Authorization", "")
            if not authorization or any(c in authorization for c in "\r\n"):
                raise ValueError("Invalid asset Authorization header")
            with tempfile.NamedTemporaryFile(mode="w", prefix="tui-stac-header-",
                                             delete=False, encoding="utf-8") as file:
                file.write("Authorization: " + authorization + "\n")
                header_path = file.name
            options["GDAL_HTTP_HEADER_FILE"] = header_path
        with rasterio.Env(**options):
            with rasterio.open("/vsicurl/" + url) as dataset:
                if dataset.count < 1:
                    return None
                if (dataset.width * dataset.height > 2_000_000 and
                        (not dataset.is_tiled or not dataset.overviews(1))):
                    return None
                bands = [1, 2, 3] if dataset.count >= 3 else [1]
                return dataset.read(
                    indexes=bands, out_shape=(len(bands), SIZE, SIZE),
                    resampling=Resampling.average, masked=True)
    finally:
        if header_path is not None:
            try:
                os.unlink(header_path)
            except OSError:
                pass


def _stretch(array, bounds=None):
    import numpy as np
    filled = np.asarray(array.astype(np.float32).filled(np.nan), dtype=np.float32)
    finite = filled[np.isfinite(filled)]
    if not finite.size:
        return np.zeros(filled.shape, dtype=np.uint8)
    if isinstance(bounds, (list, tuple)) and len(bounds) == 2:
        try:
            low, high = map(float, bounds)
        except (ValueError, TypeError):
            low, high = float(np.nanpercentile(finite, 2)), float(np.nanpercentile(finite, 98))
    else:
        low, high = float(np.nanpercentile(finite, 2)), float(np.nanpercentile(finite, 98))
    if not math.isfinite(low) or not math.isfinite(high) or high <= low:
        low, high = float(finite.min()), float(finite.max())
    if high <= low:
        return np.where(np.isfinite(filled), 128, 0).astype(np.uint8)
    return np.clip((filled - low) * 255 / (high - low), 0, 255).astype(np.uint8)


def _statistics_bounds(asset: dict):
    """Use a sensible histogram/statistics range where published."""
    for band in asset.get("raster:bands") or asset.get("bands") or []:
        if not isinstance(band, dict):
            continue
        stat = band.get("statistics") or band.get("raster:statistics") or {}
        if isinstance(stat, dict):
            bounds = [stat.get("minimum", stat.get("min")), stat.get("maximum", stat.get("max"))]
            if all(isinstance(value, (int, float)) and math.isfinite(value) for value in bounds) and bounds[1] > bounds[0]:
                return bounds
        hist = band.get("histogram") or band.get("raster:histogram") or {}
        if isinstance(hist, dict):
            counts = hist.get("buckets")
            if isinstance(counts, list) and counts and len(counts) <= 2048:
                total = sum(v for v in counts if isinstance(v, (int, float)) and v > 0)
                if total:
                    cumulative = 0
                    edges = []
                    for i, count in enumerate(counts):
                        cumulative += max(0, count) if isinstance(count, (int, float)) else 0
                        if not edges and cumulative >= total * .02:
                            edges.append(i)
                        if cumulative >= total * .98:
                            edges.append(i)
                            break
                    if len(edges) == 2 and hist.get("max", 0) > hist.get("min", 0):
                        low, high = float(hist["min"]), float(hist["max"])
                        return [low + (high-low) * edges[0] / len(counts),
                                low + (high-low) * edges[1] / len(counts)]
    return None


def _classification_colors(asset: dict, name: str):
    classes = asset.get("classification:classes")
    if not isinstance(classes, list):
        bands = asset.get("raster:bands") or asset.get("bands") or []
        classes = bands[0].get("classification:classes") if bands and isinstance(bands[0], dict) else None
    palette = {}
    if isinstance(classes, list):
        for category in classes:
            if not isinstance(category, dict):
                continue
            value = category.get("value")
            color = category.get("color_hint") or category.get("color")
            if isinstance(value, int) and isinstance(color, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", color):
                palette[value] = tuple(bytes.fromhex(color[1:]))
    if not palette and name.lower() in ("scl", "scene_classification"):
        palette = {value: tuple(bytes.fromhex(color[1:])) for value, color in _SCL_COLORS.items()}
    return palette



def _safe_arithmetic(expression, arrays):
    """Allow arithmetic-only STAC render expressions; never eval arbitrary code."""
    import numpy as np

    if not isinstance(expression, str) or len(expression) > 160:
        return None
    try:
        root = ast.parse(expression, mode="eval")
    except SyntaxError:
        return None
    if sum(1 for _ in ast.walk(root)) > 40:
        return None

    def calculate(node):
        if isinstance(node, ast.Expression):
            return calculate(node.body)
        if isinstance(node, ast.Name) and node.id in arrays:
            return arrays[node.id]
        if isinstance(node, ast.Constant) and type(node.value) in (float, int):
            if math.isfinite(node.value) and abs(node.value) <= 1e6:
                return float(node.value)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
            value = calculate(node.operand)
            return -value if isinstance(node.op, ast.USub) else value
        if isinstance(node, ast.BinOp):
            left, right = calculate(node.left), calculate(node.right)
            if isinstance(node.op, ast.Add):
                return left + right
            if isinstance(node.op, ast.Sub):
                return left - right
            if isinstance(node.op, ast.Mult):
                return left * right
            if isinstance(node.op, ast.Div):
                return np.divide(left, right + 1e-12)
        raise ValueError("Unsupported render expression")

    try:
        with np.errstate(all="ignore"):
            result = calculate(root)
        return np.ma.masked_invalid(np.ma.asarray(result))
    except (ValueError, TypeError, ZeroDivisionError, OverflowError):
        return None


def _colorize(gray, name, mapping=None):
    """Small built-in color ramps and provider-supplied categorical colors."""
    import numpy as np

    if isinstance(mapping, dict) and mapping:
        output = np.stack((gray, gray, gray), axis=-1)
        for key, color in mapping.items():
            try:
                value = int(key)
                if isinstance(color, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", color):
                    output[gray == value] = tuple(bytes.fromhex(color[1:]))
            except (TypeError, ValueError):
                continue
        return output

    ramps = {
        "rdylgn": [(0, (170, 35, 40)), (128, (250, 230, 125)), (255, (36, 140, 66))],
        "ylgn": [(0, (255, 255, 206)), (128, (120, 194, 110)), (255, (0, 105, 50))],
        "viridis": [(0, (56, 32, 105)), (128, (40, 150, 135)), (255, (245, 220, 56))],
        "terrain": [(0, (46, 104, 170)), (128, (106, 170, 97)), (255, (245, 238, 195))],
    }
    stops = ramps.get(str(name).lower())
    if not stops:
        return np.stack((gray, gray, gray), axis=-1)
    return np.stack([
        np.interp(gray, [point[0] for point in stops],
                  [point[1][channel] for point in stops]).astype("uint8")
        for channel in range(3)
    ], axis=-1)


def _raster_png(entries, spec, auth_headers=None):
    import numpy as np

    arrays = []
    for name, asset, url in entries:
        scoped = (auth_headers or {}).get(url)
        image = _raster_sample(url, scoped) if scoped else _raster_sample(url)
        if image is None:
            return None
        if len(entries) == 1 and image.shape[0] >= 3:
            arrays = [(image[i], asset, name) for i in range(3)]
        else:
            arrays.append((image[0], asset, name))
    if len(arrays) > 3:
        arrays = arrays[:3]
    expression = spec.get("expression")
    if expression:
        names = {}
        for i, (band, _, name) in enumerate(arrays):
            names["b" + str(i+1)] = band.astype(np.float32)
            if name.isidentifier():
                names[name] = band.astype(np.float32)
        result = _safe_arithmetic(expression, names)
        if result is not None and np.shape(result) == (SIZE, SIZE):
            scales = spec.get("rescale")
            bounds = scales[0] if isinstance(scales, list) and scales and isinstance(scales[0], list) else scales
            if not (isinstance(bounds, list) and len(bounds) == 2):
                bounds = [-1, 1] if "ndvi" in str(spec.get("name", "")).lower() else None
            gray = _stretch(result, bounds)
            rgb = _colorize(gray, spec.get("colormap_name") or "rdylgn")
            output = io.BytesIO()
            Image.fromarray(rgb).save(output, "PNG", optimize=True)
            return output.getvalue()
    if len(arrays) == 1:
        band, meta, name = arrays[0]
        palette = _classification_colors(meta, name)
        if palette:
            raw = np.asarray(band.astype(np.int32).filled(-99999))
            rgb = np.zeros((SIZE, SIZE, 3), dtype=np.uint8)
            for value, color in palette.items():
                rgb[raw == value] = color
        else:
            bounds = _statistics_bounds(meta)
            if isinstance(spec.get("rescale"), list) and spec["rescale"]:
                bounds = spec["rescale"][0] if isinstance(spec["rescale"][0], list) else spec["rescale"]
            gray = _stretch(band, bounds)
            rgb = _colorize(gray, spec.get("colormap_name"), spec.get("colormap"))
    else:
        channels = []
        scales = spec.get("rescale") if isinstance(spec.get("rescale"), list) else []
        for i in range(3):
            band, meta, _ = arrays[min(i, len(arrays)-1)]
            bounds = scales[i] if i < len(scales) and isinstance(scales[i], list) else _statistics_bounds(meta)
            channels.append(_stretch(band, bounds))
        rgb = np.stack(channels, axis=-1)
    output = io.BytesIO()
    Image.fromarray(rgb, mode="RGB").save(output, format="PNG", optimize=True)
    return output.getvalue()


def _cached_or_render(item: dict, item_url: str, source="auto", auth_headers=None, private=False):
    from ..stac_asset_access import selected_candidates
    auth_headers = auth_headers or {}
    # The full source metadata is included in the hash so new or replaced
    # assets do not accidentally reuse obsolete previews.
    key = hashlib.sha256(json.dumps([item_url, item.get("assets"), item.get("properties", {}).get("renders")],
             sort_keys=True, default=str).encode()).hexdigest()
    path = _ROOT / key[:2] / (key + ".png")
    try:
        if not private and not auth_headers and source == "auto" and time.time() - path.stat().st_mtime < CACHE_AGE:
            cached = path.read_bytes()
            if len(cached) <= MAX_IMAGE_BYTES:
                return cached
    except OSError:
        pass
    for option in selected_candidates(item, item_url, source):
        try:
            if option["kind"] == "image":
                url = option["assets"][0][2]
                payload = _fetch_image(url, auth_headers.get(url))
                rendered = _decode_image(payload) if payload else None
            else:
                rendered = _raster_png(option["assets"], option["render"], auth_headers)
            if rendered:
                try:
                    if private or auth_headers or source != "auto":
                        return rendered
                    path.parent.mkdir(parents=True, exist_ok=True)
                    temp = path.with_suffix(".tmp")
                    temp.write_bytes(rendered)
                    os.replace(temp, path)
                except OSError:
                    pass
                return rendered
        except (OSError, ValueError, ImportError, RuntimeError):
            continue
    return None


async def thumbnail_data_uri(item: dict, item_url: str, source="auto", auth_headers=None, private=False) -> str | None:
    """At most two concurrent blocking raster jobs for the whole application."""
    loop = asyncio.get_running_loop()
    if source == "auto" and auth_headers is None and not private:
        content = await loop.run_in_executor(_POOL, _cached_or_render, item, item_url)
    else:
        content = await loop.run_in_executor(_POOL, _cached_or_render, item, item_url,
                                             source, auth_headers, private)
    return "data:image/png;base64," + base64.b64encode(content).decode("ascii") if content else None
