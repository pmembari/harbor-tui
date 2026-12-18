"""Native Web Mercator map compositor. Fetch only visible OSM tiles."""
import math
import os
import time
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from tempfile import NamedTemporaryFile
from functools import lru_cache
import atexit
from threading import Lock

import httpx
from PIL import Image, ImageDraw

_POOL = ThreadPoolExecutor(max_workers=8, thread_name_prefix="stac-osm")
_HTTP = None
_HTTP_LOCK = Lock()

def _http_client():
    global _HTTP
    with _HTTP_LOCK:
        if _HTTP is None:
            _HTTP = httpx.Client(timeout=httpx.Timeout(2.0),
                                 limits=httpx.Limits(max_connections=8,max_keepalive_connections=8))
            atexit.register(_HTTP.close)
        return _HTTP
ROOT = Path(os.environ.get("XDG_CACHE_HOME") or Path.home()/".cache") / "tui-platform" / "osm-tiles"


def mercator(lon, lat):
    lat = max(-85.05112878, min(85.05112878, lat))
    return (lon+180)/360, (1-math.asinh(math.tan(math.radians(lat)))/math.pi)/2


def inverse(x, y):
    if not 0 <= y <= 1:
        return None
    return [(x % 1)*360-180, math.degrees(math.atan(math.sinh(math.pi*(1-2*y))))]


def tile(z,x,y):
    # Decoded tiles are reused while editing selections on the same camera;
    # a short time bucket also lets failed downloads retry later.
    return _cached_tile(z,x%(2**z),y,int(time.monotonic()//60))

@lru_cache(maxsize=128)
def _cached_tile(z, x, y, bucket):
    n = 2**z
    if not 0 <= y < n:
        return None
    x %= n
    path = ROOT / str(z) / str(x) / (str(y)+".png")
    try:
        with Image.open(path) as im:
            cached = im.convert("RGB")
        if time.time()-path.stat().st_mtime < 7*86400:
            return cached
    except (OSError, ValueError):
        cached = None
    try:
        response = _http_client().get(f"https://tile.openstreetmap.org/{z}/{x}/{y}.png",
                             headers={"User-Agent":"TUI-Platform STAC map (https://github.com/pmembari/tui-platform)"},
                             timeout=httpx.Timeout(2.0))
        response.raise_for_status()
        with Image.open(BytesIO(response.content)) as im:
            result = im.convert("RGB")
        if result.size != (256,256):
            return cached
        path.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
            result.save(tmp, format="PNG")
            name = tmp.name
        os.replace(name, path)
        return result
    except (OSError, ValueError, ImportError, httpx.HTTPError):
        return cached


def render_background(data, zoom, bearing, center, size, fit, fraction, points):
    w,h = size
    cx,cy = mercator(*center)
    angle = math.radians(bearing)
    c,s = math.cos(angle),math.sin(angle)
    polar = bool(points) and all(abs(p[1]) > 85.05112878 for p in points)
    if polar:
        # Web Mercator collapses polar polygons to a line. Render their
        # actual geometry in a local polar projection instead.
        from ..stac_map import local_footprint
        return local_footprint(data, size, zoom=1, fit=True, fraction=fraction)
    if fit and points:
        coords = [mercator(*p) for p in points]
        xs,ys = zip(*coords)
        cx,cy = (min(xs)+max(xs))/2,(min(ys)+max(ys))/2
        dx,dy = max(xs)-min(xs),max(ys)-min(ys)
        zoom = min(17,math.log2(min(max(1,w-48)/max(1e-8,abs(c)*dx+abs(s)*dy),max(1,h-48)/max(1e-8,abs(s)*dx+abs(c)*dy))/512))
    effective = max(-2,min(19,zoom+math.log2(max(.01,fraction))))
    scale = 512*2**effective
    z = max(0,min(19,round(math.log2(scale/256))))
    world = 256*2**z
    def unproject(px,py):
        dx,dy = (px-w/2)/scale,(py-h/2)/scale
        return cx+c*dx-s*dy,cy+s*dx+c*dy
    corners = [unproject(x,y) for x in (0,w) for y in (0,h)]
    xs,ys = zip(*corners)
    left,right = math.floor(min(xs)*world/256),math.floor(max(xs)*world/256)
    top,bottom = max(0,math.floor(min(ys)*world/256)),min(2**z-1,math.floor(max(ys)*world/256))
    # At world scale avoid fetching duplicate wrapped tiles.
    jobs = {(x%(2**z),y) for x in range(left,right+1) for y in range(top,bottom+1)}
    futures = {key:_POOL.submit(tile,z,*key) for key in jobs}
    tiles = {key:f.result() for key,f in futures.items()}
    mosaic = Image.new("RGB",((right-left+1)*256,max(1,bottom-top+1)*256),"#263d50")
    for x in range(left,right+1):
        for y in range(top,bottom+1):
            im = tiles[x%(2**z),y]
            if im is not None:
                mosaic.paste(im,((x-left)*256,(y-top)*256))
    k=world/scale
    image=mosaic.transform(size,Image.Transform.AFFINE,(c*k,-s*k,cx*world-left*256-(c*w-s*h)*k/2,s*k,c*k,cy*world-top*256-(s*w+c*h)*k/2),resample=Image.Resampling.BILINEAR,fillcolor="#263d50")
    image.info["projection"]=(cx,cy,c,s,scale)
    image.info["aoi_grid"]=[[inverse(*unproject(w*x/100,h*y/100)) for x in range(101)] for y in range(101)]
    image.info["camera_center"]=inverse(cx,cy)
    image.info["camera_zoom"]=zoom
    if any(im is None for im in tiles.values()):
        image.info["render_error"]="Some OSM tiles unavailable; cached imagery and footprints shown"
    return image


def copy_scene(base):
    """Copy the pixels, not the immutable 101×101 coordinate lookup grid."""
    image = Image.new(base.mode, base.size)
    image.paste(base)
    image.info = base.info.copy()
    return image


def paint_footprints(base, data):
    """Selection changes draw only vectors over the cached scene."""
    image=copy_scene(base)
    if "projection" not in base.info:
        return image
    cx,cy,c,s,scale=base.info["projection"]
    w,h=image.size
    draw=ImageDraw.Draw(image,"RGBA")
    def pixel(p):
        x,y=mercator(*p[:2])
        dx,dy=x-cx,y-cy
        return w/2+(c*dx+s*dy)*scale,h/2+(-s*dx+c*dy)*scale
    def shape(kind,coords):
        if kind=="Polygon":
            for ring in coords:
                if len(ring)>=3:
                    draw.polygon([pixel(p) for p in ring],fill=(0,217,255,45),outline=(0,217,255,255),width=2)
        elif kind=="MultiPolygon":
            for p in coords: shape("Polygon",p)
        elif kind=="LineString" and len(coords)>1:
            draw.line([pixel(p) for p in coords],fill=(0,217,255,255),width=2)
        elif kind=="MultiLineString":
            for p in coords: shape("LineString",p)
        elif kind=="Point":
            x,y=pixel(coords)
            draw.ellipse((x-4,y-4,x+4,y+4),fill=(255,206,84,255))
        elif kind=="MultiPoint":
            for p in coords: shape("Point",p)
    for feature in data.get("features",[]):
        g=feature.get("geometry") or {}
        shape(g.get("type"),g.get("coordinates",[]))
    draw.rectangle((0,h-16,w,h),fill=(0,0,0,170))
    draw.text((5,h-14),"© OpenStreetMap contributors",fill="white")
    return image


def render(data, zoom, bearing, center, size, fit, fraction, points):
    return paint_footprints(render_background(data,zoom,bearing,center,size,fit,fraction,points),data)
