"""Bounded local previews using the authenticated S3 client."""
import json
from pathlib import Path
import io
from collections import OrderedDict

TEXT_LIMIT = 256 * 1024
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

class RangeReader(io.RawIOBase):
    """Seekable, bounded S3 reader. Never falls back to a full GET."""
    block = 256 * 1024
    def __init__(self, cloud, bucket, key, size, etag):
        super().__init__()
        self.cloud, self.bucket, self.key = cloud, bucket, key
        self.size, self.etag, self.pos = size, etag, 0
        self.cache = OrderedDict()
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
                if len(self.cache) > 256:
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

def raster_preview(cloud, bucket, key, width=120, height=80):
    try:
        import rasterio
        import numpy as np
        from rasterio.windows import Window
    except ImportError:
        raise ValueError("Install optional raster support: pip install 'harbor-tui[raster]'") from None
    meta = cloud.request("head_object", Bucket=bucket, Key=key)
    size, etag = meta["ContentLength"], meta.get("ETag")
    if not size or not etag:
        raise ValueError("Raster size and ETag required for consistent range reads")
    readers = []
    def opener(path, mode="rb"):
        if path != "preview.tif":
            raise FileNotFoundError(path)
        reader = RangeReader(cloud, bucket, key, size, etag)
        readers.append(reader)
        return reader
    try:
        with rasterio.Env(GDAL_CACHEMAX=128*1024*1024, GDAL_NUM_THREADS="1", GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR"):
            with rasterio.open("preview.tif", opener=opener, driver="GTiff", sharing=False) as src:
                bh, bw = src.block_shapes[0]
                if bh*bw*np.dtype(src.dtypes[0]).itemsize*src.count > 128*1024*1024:
                    raise ValueError("Raster block exceeds local decode budget")
                if src.overviews(1):
                    window = Window(0, 0, src.width, src.height)
                    scope = "overview"
                else:
                    w, h = min(src.width, 2048), min(src.height, 2048)
                    window = Window((src.width-w)//2, (src.height-h)//2, w, h)
                    scope = "central window (no overview)"
                from rasterio.enums import Resampling
                from rich.text import Text
                width = max(16, min(240, int(width)))
                height = max(16, min(240, int(height)))
                aspect = window.width / max(1, window.height)
                width = min(width, max(1, round(height * aspect)))
                height = min(height, max(2, round(width / aspect)))
                height = max(2, height // 2 * 2)
                arr = src.read(1, window=window, out_shape=(height,width), masked=True, resampling=Resampling.average)
                arr = np.ma.masked_invalid(arr.astype("float64"))
                values = arr.compressed()
                lo, hi = (float(values.min()), float(values.max())) if values.size else (0,0)
                positive = values[values > lo]
                low, high = (float(np.percentile(positive, 2)), float(np.percentile(positive, 98))) if positive.size else (lo,hi)
                palette = ["#25334b","#245b85","#168e9b","#40b89b","#a3d66b","#f1df63","#f6a348","#e85a42","#b51d45"]
                def color(v):
                    if np.ma.is_masked(v):
                        return "#10151c"
                    if high <= low:
                        return palette[4] if float(v) > lo else palette[0]
                    ratio = max(0., min(1., (float(v)-low)/(high-low))) ** 0.55
                    return palette[min(8, int(ratio*8))]
                rendered = Text(no_wrap=True, overflow="crop")
                for y in range(0,height,2):
                    for x in range(width):
                        rendered.append("▀", style=f"{color(arr[y,x])} on {color(arr[y+1,x])}")
                    rendered.append("\n")
                legend = Text("NoData  ")
                legend.append("  ", style="on #10151c")
                legend.append(f"  Low {low:g}  ")
                for c in palette:
                    legend.append("  ", style=f"on {c}")
                legend.append(f"  High {high:g} (contrast stretch)")
                note = f"Band 1 | {scope} | {src.width} x {src.height} | {src.crs} | {width} x {height} preview | sampled range {lo:g} to {hi:g}"
        return {"raster": rendered, "legend": legend, "note": note + f" | {sum(r.received for r in readers):,} bytes fetched"}
    finally:
        for reader in readers:
            reader.close()
