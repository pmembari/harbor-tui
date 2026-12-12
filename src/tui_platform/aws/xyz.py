"""Visible-extent OpenStreetMap tiles, independent of scientific raster values."""
import math
import io
import time
from collections import OrderedDict
from urllib.request import Request, urlopen
from threading import Lock

WORLD = 20037508.342789244
CACHE = OrderedDict()
LOCK = Lock()

# Public visualization services; no network access until explicitly selected.
PROVIDERS = {
    "google": ("Google Satellite", "", 20, "Google Maps"),
    "railway": ("OpenRailwayMap", "https://a.tiles.openrailwaymap.org/standard/{z}/{x}/{y}.png", 19, "© OpenStreetMap contributors | OpenRailwayMap"),
    "osm": ("OpenStreetMap", "https://tile.openstreetmap.org/{z}/{x}/{y}.png", 18, "© OpenStreetMap contributors"),
    "blue-marble": ("NASA Blue Marble", "https://gibs.earthdata.nasa.gov/wmts/epsg3857/best/BlueMarble_ShadedRelief_Bathymetry/default/GoogleMapsCompatible_Level8/{z}/{y}/{x}.jpeg", 8, "NASA EOSDIS GIBS / Blue Marble"),
    "modis": ("MODIS Terra true color", "https://gibs.earthdata.nasa.gov/wmts/epsg3857/best/MODIS_Terra_CorrectedReflectance_TrueColor/default/{date}/GoogleMapsCompatible_Level9/{z}/{y}/{x}.jpeg", 9, "NASA EOSDIS GIBS / MODIS Terra"),
    "viirs": ("VIIRS true color", "https://gibs.earthdata.nasa.gov/wmts/epsg3857/best/VIIRS_SNPP_CorrectedReflectance_TrueColor/default/{date}/GoogleMapsCompatible_Level9/{z}/{y}/{x}.jpeg", 9, "NASA EOSDIS GIBS / VIIRS SNPP"),
}

def tile(z, x, y, provider="osm", date=""):
    from PIL import Image
    key = provider,date,z,x,y
    with LOCK:
        entry = CACHE.get(key)
        if entry and entry[0] > time.monotonic():
            CACHE.move_to_end(key)
            return entry[1]
        req = Request(PROVIDERS[provider][1].format(z=z,x=x,y=y,date=date),
                      headers={"User-Agent": "harbor-tui/1.0 (https://github.com/pmembari/tui-platform)"})
        with urlopen(req, timeout=8) as response:
            data = response.read(1024*1024+1)
            if len(data)>1024*1024:
                raise ValueError("Oversized XYZ tile")
            control = response.headers.get("Cache-Control", "")
        image = Image.open(io.BytesIO(data))
        if image.width != image.height or image.width not in (256, 512, 1024):
            raise ValueError(f"Unexpected {provider} tile dimensions: {image.size}")
        image = image.convert("RGBA" if provider == "railway" else "RGB")
        if image.size != (256, 256):
            image = image.resize((256, 256), Image.Resampling.LANCZOS)
        if "no-store" not in control and "no-cache" not in control:
            age = next((p.strip()[8:] for p in control.split(",") if p.strip().startswith("max-age=")), "604800")
            CACHE[key] = (time.monotonic()+max(0,int(age)), image)
            while len(CACHE)>128:
                CACHE.popitem(last=False)
        return image

def render_osm(info, shape, provider="osm", date=""):
    import numpy as np
    from PIL import Image
    from affine import Affine
    from rasterio.warp import transform_bounds, reproject, Resampling
    from rasterio.transform import from_bounds
    h,w = shape
    left,bottom,right,top = transform_bounds(info["crs"], "EPSG:3857", *info["bounds"], densify_pts=21)
    left,bottom = max(-WORLD,left),max(-WORLD,bottom)
    right,top = min(WORLD,right),min(WORLD,top)
    if not left<right or not bottom<top:
        raise ValueError("Extent outside XYZ coverage")
    z = max(0,min(PROVIDERS[provider][2],int(math.log2(2*WORLD/max((right-left)/w,(top-bottom)/h)/256))))
    while True:
        n=2**z
        step=2*WORLD/n
        x0=max(0,int((left+WORLD)/step)); x1=min(n-1,int((right+WORLD)/step))
        y0=max(0,int((WORLD-top)/step)); y1=min(n-1,int((WORLD-bottom)/step))
        if (x1-x0+1)*(y1-y0+1)<=16 or z==0:
            break
        z-=1
    google = None
    if provider == "google":
        from .google_satellite import GoogleSatellite
        google = GoogleSatellite()
    mosaic=Image.new("RGBA" if provider == "railway" else "RGB",((x1-x0+1)*256,(y1-y0+1)*256))
    for y in range(y0,y1+1):
        for x in range(x0,x1+1):
            mosaic.paste(google.tile(z,x,y) if google else tile(z,x,y,provider,date),((x-x0)*256,(y-y0)*256))
    source=np.asarray(mosaic).transpose(2,0,1)
    dest=np.zeros((source.shape[0],h,w),dtype=np.uint8)
    src_transform=from_bounds(-WORLD+x0*step,WORLD-(y1+1)*step,-WORLD+(x1+1)*step,WORLD-y0*step,mosaic.width,mosaic.height)
    dst_transform=Affine(*info["transform"])*Affine.scale(info["window"][2]/w,info["window"][3]/h)
    reproject(source,dest,src_transform=src_transform,src_crs="EPSG:3857",
              dst_transform=dst_transform,dst_crs=info["crs"],resampling=Resampling.bilinear)
    image = Image.fromarray(dest.transpose(1,2,0))
    if google:
        image.info["attribution"] = google.attribution(z, transform_bounds(info["crs"],"EPSG:4326",*info["bounds"]))
    return image
