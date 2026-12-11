"""Local single-band polygon crop using bounded S3 range reads."""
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


def export_aoi(cloud, bucket, key, band, points, destination):
    import numpy as np
    import rasterio
    from rasterio.features import geometry_window, geometry_mask
    from rasterio.windows import Window
    if len(set(map(tuple, points))) < 3:
        raise ValueError("AOI requires three distinct vertices")
    if not np.isfinite(points).all():
        raise ValueError("Invalid AOI coordinates")
    ring = [list(p) for p in points]
    geometry = {"type":"Polygon", "coordinates":[ring+[ring[0]]]}
    target = Path(destination).expanduser()
    if target.suffix.lower() not in (".tif", ".tiff") or target.exists():
        raise ValueError("Choose a new .tif destination")
    meta = cloud.request("head_object", Bucket=bucket, Key=key)
    if not meta.get("ETag"):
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
            with rasterio.open("aoi.tif", opener=opener, driver="GTiff", sharing=False) as src:
                if not src.crs:
                    raise ValueError("Source CRS required")
                bh,bw = src.block_shapes[band-1]
                if bh*bw*np.dtype(src.dtypes[band-1]).itemsize > 128*1024*1024:
                    raise ValueError("Source block exceeds decode budget")
                crop = geometry_window(src,[geometry])
                width,height = int(crop.width),int(crop.height)
                profile = dict(driver="GTiff",width=width,height=height,count=1,
                    dtype=src.dtypes[band-1],crs=src.crs,transform=src.window_transform(crop),
                    nodata=src.nodatavals[band-1],compress="deflate",tiled=True,
                    blockxsize=256,blockysize=256,BIGTIFF="IF_SAFER")
                with rasterio.open(temp,"w",**profile) as dst:
                    for _,win in dst.block_windows(1):
                        source = Window(crop.col_off+win.col_off,crop.row_off+win.row_off,win.width,win.height)
                        data = src.read(band,window=source,masked=True)
                        inside = geometry_mask([geometry],out_shape=data.shape,transform=src.window_transform(source),invert=True)
                        valid = inside & ~np.ma.getmaskarray(data) & np.isfinite(data.data)
                        dst.write(np.where(valid,data.data,profile["nodata"] if profile["nodata"] is not None else 0),1,window=win)
                        dst.write_mask(valid.astype("uint8")*255,window=win)
        os.link(temp,target)
        return {"width":width,"height":height,"bytes_fetched":sum(x.received for x in readers)}
    finally:
        for reader in readers:
            reader.close()
        Path(temp).unlink(missing_ok=True)
