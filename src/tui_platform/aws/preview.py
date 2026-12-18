"""Bounded local previews using the authenticated S3 client."""
import json
from pathlib import Path
import io
from collections import OrderedDict
from threading import RLock
from .cancellation import checkpoint

from .raster_render import DEFAULT_COLORMAP, DEFAULT_STRETCH, render as render_raster

TEXT_LIMIT = 256 * 1024
RANGE_BLOCK = 1024 * 1024
RASTER_LIMIT = 512 * 1024 * 1024
MEMORY_BUDGET = 2 * 1024**3
LEXERS = {".json": "json", ".yaml": "yaml", ".yml": "yaml", ".cwl": "yaml",
          ".xml": "xml", ".html": "html", ".md": "markdown", ".csv": "text",
          ".txt": "text", ".log": "text", ".py": "python", ".sh": "bash"}

def read_bytes(cloud, bucket, key, limit):
    response = cloud.request("get_object", Bucket=bucket, Key=key, Range=f"bytes=0-{limit-1}")
    body = response["Body"]
    try:
        return body.read(limit)
    finally:
        body.close()

def preview(cloud, bucket, key, size, width=120, height=80):
    suffix = Path(key).suffix.lower()
    if suffix in LEXERS:
        data = read_bytes(cloud, bucket, key, TEXT_LIMIT)
        truncated = size is None or size > len(data)
        value = data.decode("utf-8", errors="replace")
        if suffix == ".json" and not truncated:
            try:
                value = json.dumps(json.loads(value), indent=2, ensure_ascii=False)
            except (ValueError, RecursionError):
                pass
        return {"text": value, "lexer": LEXERS[suffix], "note": "Partial preview (256 KiB maximum)" if truncated else "Text preview"}
    if suffix not in (".tif", ".tiff"):
        raise ValueError("No preview available for this file type")
    return raster_preview(cloud, bucket, key, width, height)

class RasterCache:
    """One open raster snapshot; bounded compressed blocks shared across viewports."""
    def __init__(self):
        self.lock = RLock()
        self.blocks = OrderedDict()
        self.meta = None
        self.identity = None
        self.scene = None
        self.local_directory = None
        self.levels = OrderedDict()
        self.level_bytes = 0
        self.level_budget = 256 * 1024**2
        # Reserve 512 MiB of the 2 GiB target for decoding and rendering.
        self.max_blocks = (MEMORY_BUDGET - 768 * 1024**2) // RANGE_BLOCK


class RangeReader(io.RawIOBase):
    """Seekable, bounded S3 reader. Never falls back to a full GET."""
    block = RANGE_BLOCK
    def __init__(self, cloud, bucket, key, size, etag, cache=None):
        super().__init__()
        self.cloud, self.bucket, self.key = cloud, bucket, key
        self.size, self.etag, self.pos = size, etag, 0
        self.shared = cache or RasterCache()
        self.cache = self.shared.blocks
        self.received = 0

    def readable(self): return True
    def seekable(self): return True
    def tell(self): return self.pos

    def seek(self, offset, whence=0):
        pos = offset if whence == 0 else self.pos + offset if whence == 1 else self.size + offset
        if pos < 0:
            raise ValueError("Negative raster seek")
        self.pos = pos
        return pos

    def read(self, n=-1):
        n = min(n if n >= 0 else self.size-self.pos, self.size-self.pos)
        if n <= 0:
            return b""
        if n > 8 * 1024 * 1024:
            raise ValueError("Raster read exceeds per-request budget")
        out = bytearray()
        while n:
            checkpoint()
            start = self.pos // self.block * self.block
            end = min(start+self.block, self.size)-1
            if start not in self.cache:
                length = end-start+1
                if self.received + length > RASTER_LIMIT:
                    raise ValueError("Raster preview transfer budget exhausted")
                args = dict(Bucket=self.bucket, Key=self.key, Range=f"bytes={start}-{end}")
                if self.etag:
                    args["IfMatch"] = self.etag
                response = self.cloud.request("get_object", **args)
                body = response["Body"]
                try:
                    if response.get("ContentRange") != f"bytes {start}-{end}/{self.size}":
                        raise ValueError("Storage did not honor raster byte range")
                    data = body.read(length)
                    if len(data) != length:
                        raise ValueError("Incomplete raster byte range")
                finally:
                    body.close()
                self.received += length
                self.cache[start] = data
                if len(self.cache) > self.shared.max_blocks:
                    self.cache.popitem(last=False)
            self.cache.move_to_end(start)
            offset = self.pos-start
            piece = self.cache[start][offset:offset+n]
            out.extend(piece)
            self.pos += len(piece)
            n -= len(piece)
        return bytes(out)

    def readinto(self, buffer):
        data = self.read(len(buffer))
        buffer[:len(data)] = data
        return len(data)

def viewport_window(width, height, zoom=1.0, center=(0.5, 0.5), *, has_overviews=True, aspect=None):
    """Geographic viewport: zoom 1 always fits the entire raster."""
    from rasterio.windows import Window

    zoom = max(1.0, min(64.0, float(zoom)))
    base_w = width
    base_h = height
    view_w = max(1, min(width, int(round(base_w / zoom))))
    view_h = max(1, min(height, int(round(base_h / zoom))))
    if aspect and aspect > 0:
        view_w = max(1, round(view_h * aspect))
        if view_w > width:
            view_w = width
            view_h = max(1, round(view_w / aspect))
        view_h = min(height, view_h)
    cx = max(0., min(1., float(center[0]))) * width
    cy = max(0., min(1., float(center[1]))) * height
    x = max(0, min(width-view_w, int(round(cx-view_w/2))))
    y = max(0, min(height-view_h, int(round(cy-view_h/2))))
    return Window(x, y, view_w, view_h)


def raster_preview(cloud, bucket, key, width=120, height=80, *,
                   band=1, zoom=1.0, center=(0.5, 0.5),
                   colormap=DEFAULT_COLORMAP, stretch=DEFAULT_STRETCH, native=False, cache=None):
    """Render a sampled remote Rasterio window; never issue a full-object GET."""
    try:
        import rasterio
        import numpy as np
        from rasterio.enums import Resampling
    except ImportError:
        raise ValueError("Install optional raster support: pip install 'tui-platform[raster]'") from None
    cache = cache or RasterCache()
    with cache.lock:
        identity = (id(cloud), bucket, key)
        if cache.identity is not None and cache.identity != identity:
            raise ValueError("Raster cache belongs to another object")
        cache.identity = identity
        fetched = 0
        if cache.scene is None:
            cache.scene, fetched = _load_scene(cloud, bucket, key, cache)
            cache.blocks.clear()
        return _render_scene(cache.scene, width, height, band, zoom, center,
                             colormap, stretch, native, fetched)


def _load_scene(cloud, bucket, key, cache):
    """Load a bounded full-extent snapshot once, including all bands."""
    import math
    import numpy as np
    import rasterio
    from rasterio.enums import Resampling
    meta = cloud.request("head_object", Bucket=bucket, Key=key)
    size, etag = meta["ContentLength"], meta.get("ETag")
    if not size or not etag:
        raise ValueError("Raster size and ETag required")
    readers = []
    def opener(path, mode="rb"):
        if path != "preview.tif":
            raise FileNotFoundError(path)
        reader = RangeReader(cloud, bucket, key, size, etag, cache)
        readers.append(reader)
        return reader
    try:
        with rasterio.Env(GDAL_CACHEMAX=128*1024*1024, GDAL_NUM_THREADS="1",
                          GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR"):
            with rasterio.open("preview.tif", opener=opener, driver="GTiff", sharing=False) as src:
                # Reserve 256 MiB for persistent float32 samples and masks.
                scale = min(1., math.sqrt(cache.level_budget / (5*src.count*src.width*src.height)))
                w, h = max(1, int(src.width*scale)), max(1, int(src.height*scale))
                if w*h*src.count*5 > cache.level_budget:
                    raise ValueError("Raster scene exceeds memory budget")
                arrays, infos = [], []
                for i in range(1, src.count+1):
                    checkpoint()
                    bh,bw = src.block_shapes[i-1]
                    if bh*bw*np.dtype(src.dtypes[i-1]).itemsize > 128*1024*1024:
                        raise ValueError("Raster block exceeds local decode budget")
                    arr = src.read(i, out_shape=(h,w), out_dtype="float32",
                                   masked=True, resampling=Resampling.nearest)
                    arrays.append(np.ma.masked_invalid(arr, copy=False))
                    infos.append(dict(band=i, bands=src.count, dtype=src.dtypes[i-1],
                        width=src.width, height=src.height, crs=str(src.crs or "unknown"),
                        nodata=src.nodatavals[i-1], compression=str(src.compression.value) if src.compression else "unknown",
                        block=[bh,bw], overviews=src.overviews(i), file_bounds=tuple(src.bounds)))
                checkpoint()
                scene = (arrays, infos, src.transform)
        return scene, sum(r.received for r in readers)
    finally:
        for reader in readers:
            reader.close()


def _render_scene(scene, width, height, band, zoom, center, colormap, stretch, native, fetched):
    import numpy as np
    from rasterio.windows import transform, bounds
    if isinstance(scene[0], str) and scene[0] == "local":
        return _render_local(scene[1], width, height, band, zoom, center, colormap, stretch, native, fetched)
    arrays, infos, affine = scene
    if not 1 <= int(band) <= len(arrays):
        raise ValueError("Raster band outside available range")
    source = arrays[int(band)-1]
    info = dict(infos[int(band)-1])
    window = viewport_window(info["width"], info["height"], zoom, center, aspect=(width/height if native and zoom > 1 else None))
    width, height = max(8,min(240,int(width))), max(8,min(160,int(height)))
    if native:
        width,height = min(1600,width*10),min(1600,height*10)
    aspect = window.width/window.height
    width = min(width,max(8,round(height*aspect)))
    height = min(height,max(8,round(width/aspect)))
    height += height%2
    sh,sw = source.shape
    xs = np.clip(((window.col_off+(np.arange(width)+.5)*window.width/width)*sw/info["width"]).astype(int),0,sw-1)
    ys = np.clip(((window.row_off+(np.arange(height)+.5)*window.height/height)*sh/info["height"]).astype(int),0,sh-1)
    arr = source[np.ix_(ys,xs)].astype("float64")
    rendered,legend,stats = render_raster(arr,colormap,stretch,native=native)
    valid = arr.compressed()
    stats.update(mean=float(valid.mean()) if valid.size else None,
                 median=float(np.median(valid)) if valid.size else None,
                 stddev=float(valid.std()) if valid.size else None)
    info.update(bounds=tuple(bounds(window,affine)), window=[int(window.col_off),int(window.row_off),int(window.width),int(window.height)],
                transform=list(transform(window,affine))[:6], zoom=zoom, center=center,
                scene_shape=[sh,sw])
    return dict(raster=rendered,legend=legend,note=f"RAM snapshot | {sw:,} × {sh:,} samples",
                pixels=arr,raster_stats=stats,raster_info=info,histogram=sampled_histogram(valid),
                colormap=colormap,stretch=stretch,bytes_fetched=fetched,cache_hit=not fetched)


def sampled_histogram(values, bins=32):
    """Equal-width bins of finite, unmasked sampled values, not stretched colors."""
    import numpy as np
    values = np.ma.masked_invalid(np.ma.asarray(values, dtype="float64")).compressed()
    if not values.size:
        return {"counts": [], "edges": []}
    counts, edges = np.histogram(values, bins=bins)
    return {"counts": counts.tolist(), "edges": edges.tolist()}


def histogram_text(histogram, stats, rows=6):
    """Show both count scales without discarding low-frequency bins."""
    import math
    counts, edges = histogram["counts"], histogram["edges"]
    if not counts:
        return "No valid pixels"
    peak = max(counts)
    lines = []
    for label, transform in (("Linear", float), ("Log (1 + count)", math.log1p)):
        top = transform(peak)
        heights = [math.ceil(rows * transform(n) / top) if n and top else 0 for n in counts]
        lines.append(f"{label} | peak {peak:,}")
        for level in range(rows, 0, -1):
            lines.append("│" + "".join("█" if h >= level else " " for h in heights))
        lines.append("└" + "─" * len(counts))
    lines.append(f"Range {edges[0]:.5g} to {edges[-1]:.5g} | n={sum(counts):,}")
    lo, hi = stats.get("display_min"), stats.get("display_max")
    if lo is not None and hi is not None:
        lines.append(f"Stretch limits: {lo:.5g} to {hi:.5g}")
    return "\n".join(lines)


def _render_local(path, width, height, band, zoom, center, colormap, stretch, native, fetched):
    """Read only a display-sized window from the complete local original."""
    import numpy as np
    import rasterio
    from rasterio.enums import Resampling
    from rasterio.windows import transform, bounds
    with rasterio.Env(GDAL_CACHEMAX=128*1024**2, GDAL_NUM_THREADS="1"):
        with rasterio.open(path) as src:
            width, height = max(8,min(240,int(width))), max(8,min(160,int(height)))
            aspect = width / height
            if native:
                width,height = min(1600,width*10),min(1600,height*10)
                # Fit the whole dataset initially, then retain viewport proportions.
                base_h = max(src.height, src.width / aspect)
                view_h = max(1, round(base_h / max(.03125, min(64., zoom))))
                view_w = max(1, round(view_h * aspect))
                from rasterio.windows import Window
                window = Window(round(center[0]*src.width-view_w/2),
                                round(center[1]*src.height-view_h/2), view_w, view_h)
            else:
                window = viewport_window(src.width, src.height, zoom, center)
                aspect = window.width/window.height
                width = min(width,max(8,round(height*aspect)))
                height = min(height,max(8,round(width/aspect)))
            height += height%2
            checkpoint()
            arr = np.ma.masked_invalid(src.read(band, window=window, out_shape=(height,width),
                    masked=True, boundless=True, resampling=Resampling.nearest))
            bh,bw = src.block_shapes[band-1]
            info = dict(band=band,bands=src.count,dtype=src.dtypes[band-1],width=src.width,height=src.height,
                crs=str(src.crs or "unknown"),nodata=src.nodatavals[band-1],
                compression=str(src.compression.value) if src.compression else "unknown",
                block=[bh,bw],overviews=src.overviews(band),file_bounds=tuple(src.bounds),
                bounds=tuple(bounds(window,src.transform)),window=[int(window.col_off),int(window.row_off),int(window.width),int(window.height)],
                transform=list(transform(window,src.transform))[:6],zoom=zoom,center=center)
    rendered,legend,stats = render_raster(arr,colormap,stretch,native=native)
    valid = arr.compressed().astype("float64")
    stats.update(mean=float(valid.mean()) if valid.size else None,median=float(np.median(valid)) if valid.size else None,
                 stddev=float(valid.std()) if valid.size else None)
    return dict(raster=rendered,legend=legend,note="Full original on local disk",pixels=arr,
                raster_stats=stats,raster_info=info,histogram=sampled_histogram(valid),
                colormap=colormap,stretch=stretch,bytes_fetched=fetched,cache_hit=not fetched)
