from .cancellation import checkpoint
"""Local polygon crop using bounded S3 range reads."""
import os
import tempfile
from pathlib import Path

from .preview import RangeReader


def polygon_overlay(result, points):
    """Mark vertices and edges on the classic Rich half-block canvas."""
    from affine import Affine
    import math
    text = result["raster"].copy()
    if not points or not text.plain:
        return text
    info = result["raster_info"]
    h, w = result["pixels"].shape
    inv = ~Affine(*info["transform"])
    coords = [(x*w/info["window"][2], y*h/info["window"][3]/2) for x,y in (inv * pt for pt in points)]
    lines = text.plain.splitlines(keepends=True)
    offsets = []
    pos = 0
    for line in lines:
        offsets.append(pos)
        pos += len(line)
    def mark(x,y):
        x,y = int(x),int(y)
        if 0 <= y < len(lines) and 0 <= x < len(lines[y].rstrip("\n")):
            start = offsets[y]+x
            text.stylize("bold white on #e11d48", start, start+1)
    for i, (x,y) in enumerate(coords):
        mark(x,y)
        if len(coords) > 1:
            xx,yy = coords[(i+1)%len(coords)]
            steps = min(4096, max(1, math.ceil(max(abs(xx-x),abs(yy-y)))))
            for j in range(steps+1):
                mark(x+(xx-x)*j/steps,y+(yy-y)*j/steps)
    return text


def export_aoi(cloud, bucket, key, band, points, destination, output_crs=None, resampling="nearest", local_source=None):
    import numpy as np
    import rasterio
    from rasterio.features import geometry_window, geometry_mask
    from rasterio.windows import Window
    from rasterio.warp import calculate_default_transform, transform_geom
    from rasterio.vrt import WarpedVRT
    from rasterio.enums import Resampling
    from contextlib import ExitStack
    if len(set(map(tuple, points))) < 3:
        raise ValueError("AOI requires three distinct vertices")
    if not np.isfinite(points).all():
        raise ValueError("Invalid AOI coordinates")
    ring = [list(p) for p in points]
    geometry = {"type":"Polygon", "coordinates":[ring+[ring[0]]]}
    target = Path(destination).expanduser()
    if target.suffix.lower() not in (".tif", ".tiff") or target.exists():
        raise ValueError("Choose a new .tif destination")
    meta = {} if local_source else cloud.request("head_object", Bucket=bucket, Key=key)
    if not local_source and not meta.get("ETag"):
        raise ValueError("Source ETag required")
    readers = []
    def opener(path, mode="rb"):
        if path != "aoi.tif":
            raise FileNotFoundError(path)
        reader = RangeReader(cloud,bucket,key,meta["ContentLength"],meta["ETag"])
        readers.append(reader)
        return reader
    fd, temp = tempfile.mkstemp(suffix=".tif", dir=target.parent)
    os.close(fd)
    try:
        with rasterio.Env(GDAL_CACHEMAX=128*1024*1024, GDAL_NUM_THREADS="1", GDAL_TIFF_INTERNAL_MASK=True):
            with (rasterio.open(local_source) if local_source else rasterio.open("aoi.tif", opener=opener, driver="GTiff", sharing=False)) as src:
                if not src.crs:
                    raise ValueError("Source CRS required")
                bands = list(range(1, src.count+1)) if band is None else [band]
                if len({src.dtypes[i-1] for i in bands}) != 1:
                    raise ValueError("Mixed band data types cannot be preserved in one GeoTIFF")
                for i in bands:
                    bh,bw = src.block_shapes[i-1]
                    if bh*bw*np.dtype(src.dtypes[i-1]).itemsize > 128*1024*1024:
                        raise ValueError("Source block exceeds decode budget")
                band = bands[0]
                if output_crs and rasterio.crs.CRS.from_user_input(output_crs) != src.crs:
                    geometry = transform_geom(src.crs, output_crs, geometry)
                    vrt = WarpedVRT(src, crs=output_crs, resampling=Resampling[resampling], warp_mem_limit=128, add_alpha=True)
                    # VRT lifetime is bounded by the source context; close explicitly below.
                    src_view = vrt
                else:
                    vrt = None
                    src_view = src
                crop = geometry_window(src_view,[geometry])
                width,height = int(crop.width),int(crop.height)
                profile = dict(driver="GTiff",width=width,height=height,count=len(bands),
                    dtype=src.dtypes[band-1],crs=src_view.crs,transform=src_view.window_transform(crop),
                    nodata=src.nodatavals[band-1],compress="deflate",tiled=True,
                    blockxsize=256,blockysize=256,BIGTIFF="IF_SAFER")
                with rasterio.open(temp,"w",**profile) as dst:
                    for _,win in dst.block_windows(1):
                        checkpoint()
                        source = Window(crop.col_off+win.col_off,crop.row_off+win.row_off,win.width,win.height)
                        inside = geometry_mask([geometry],out_shape=(int(win.height),int(win.width)),transform=src_view.window_transform(source),invert=True)
                        any_valid = np.zeros(inside.shape, dtype=bool)
                        for out_band, source_band in enumerate(bands, 1):
                            data = src_view.read(source_band,window=source,masked=True)
                            valid = inside & ~np.ma.getmaskarray(data) & np.isfinite(data.data)
                            dst.write(np.where(valid,data.data,profile["nodata"] if profile["nodata"] is not None else 0),out_band,window=win)
                            any_valid |= valid
                        dst.write_mask(any_valid.astype("uint8")*255,window=win)
                if vrt is not None:
                    vrt.close()
        checkpoint()
        os.link(temp,target)
        return {"width":width,"height":height,"bands":len(bands),"bytes_fetched":sum(x.received for x in readers)}
    finally:
        for reader in readers:
            reader.close()
        Path(temp).unlink(missing_ok=True)

def parse_wkt(value):
    import re
    import math
    match = re.fullmatch(r"\s*POLYGON\s*\(\s*\(([^()]+)\)\s*\)\s*", value, re.I)
    if not match:
        raise ValueError("Expected a single-ring POLYGON WKT")
    try:
        pts = [tuple(map(float, item.split())) for item in match[1].split(",")]
    except ValueError:
        raise ValueError("Invalid WKT coordinates") from None
    if len(pts)<4 or pts[0]!=pts[-1] or len(set(pts[:-1]))<3 or any(len(p)!=2 or not all(map(math.isfinite,p)) or abs(p[0])>180 or abs(p[1])>90 for p in pts):
        raise ValueError("Expected closed longitude/latitude polygon in EPSG:4326")
    return pts[:-1]


def to_wkt(points, crs):
    from rasterio.warp import transform
    if len(points)<3:
        return ""
    x,y = transform(crs,"EPSG:4326",*[list(v) for v in zip(*points)])
    ring = list(zip(x,y))
    return "POLYGON ((" + ", ".join(f"{a:.9f} {b:.9f}" for a,b in ring+[ring[0]]) + "))"


def from_wkt(value, crs):
    from rasterio.warp import transform
    pts = parse_wkt(value)
    x,y = transform("EPSG:4326",crs,*[list(v) for v in zip(*pts)])
    return list(zip(x,y))
