"""Terrain display helpers; elevations are in metres."""
import numpy as np

def load_dem(path, info, shape):
    import rasterio
    from rasterio.vrt import WarpedVRT
    from rasterio.enums import Resampling
    from affine import Affine
    h,w = shape
    transform = Affine(*info["transform"]) * Affine.scale(info["window"][2]/w, info["window"][3]/h)
    with rasterio.open(path) as src:
        with WarpedVRT(src, crs=info["crs"], transform=transform, width=w, height=h,
                       dtype="float32", nodata=float("nan"), resampling=Resampling.bilinear) as vrt:
            return vrt.read(1, masked=True).filled(np.nan)

def terrain_metrics(dem, info):
    from affine import Affine
    from pyproj import CRS, Transformer
    h,w = dem.shape
    a = Affine(*info["transform"]) * Affine.scale(info["window"][2]/w, info["window"][3]/h)
    x,y = a*(w/2,h/2)
    crs = CRS.from_user_input(info["crs"])
    tr = Transformer.from_crs(crs, 4326, always_xy=True)
    geod = CRS.from_epsg(4326).get_geod()
    p = tr.transform(x,y)
    dx = geod.inv(*p,*tr.transform(*(a*(w/2+1,h/2))))[2]
    dy = geod.inv(*p,*tr.transform(*(a*(w/2,h/2+1))))[2]
    if min(dx,dy)<=0 or min(h,w)<2:
        raise ValueError("Invalid terrain spacing")
    gy,gx = np.gradient(dem,dy,dx)
    slope = np.degrees(np.arctan(np.hypot(gx,gy)))
    aspect = (np.degrees(np.arctan2(-gx,gy))+360)%360
    shade = np.clip((1+gx-gy)/np.sqrt(3*(1+gx*gx+gy*gy)),0,1)
    return slope,aspect,shade,dx,dy

def perspective(dem, texture, pitch=45, azimuth=30, exaggeration=1, spacing=(1,1)):
    from PIL import Image, ImageDraw
    h,w = dem.shape
    stride=max(1,int(np.ceil(max(h,w)/96)))
    ys=np.unique(np.r_[np.arange(0,h,stride),h-1])
    xs=np.unique(np.r_[np.arange(0,w,stride),w-1])
    z=dem[np.ix_(ys,xs)]
    if not np.isfinite(z).any():
        raise ValueError("DEM has no valid elevations")
    x,y=np.meshgrid(xs*spacing[0],ys*spacing[1])
    x-=x.mean(); y-=y.mean()
    z=(z-np.nanmin(z))*exaggeration
    a,p=np.radians([azimuth,pitch])
    u=x*np.cos(a)-y*np.sin(a)
    v=x*np.sin(a)+y*np.cos(a)
    screen=v*np.sin(p)-z*np.cos(p)
    depth=v*np.cos(p)+z*np.sin(p)
    scale=min((w-12)/max(np.ptp(u),1),(h-12)/max(np.nanmax(screen)-np.nanmin(screen),1))
    u=u*scale+w/2
    screen=(screen-(np.nanmax(screen)+np.nanmin(screen))/2)*scale+h/2
    out=Image.new("RGB",(w,h),"#10151c")
    draw=ImageDraw.Draw(out)
    rgb=np.asarray(texture.convert("RGB"))
    cells=[]
    for j in range(len(ys)-1):
        for i in range(len(xs)-1):
            ids=[(j,i),(j,i+1),(j+1,i+1),(j+1,i)]
            if all(np.isfinite(z[k]) for k in ids):
                cells.append((sum(depth[k] for k in ids),ids,tuple(map(int,rgb[ys[j],xs[i]]))))
    for _,ids,color in sorted(cells,key=lambda c:c[0]):
        draw.polygon([(float(u[k]),float(screen[k])) for k in ids],fill=color)
    return out


def elevation_range(dem):
    """Report only measured, finite elevations; never format an all-NaN DEM."""
    valid = np.isfinite(dem)
    if not valid.any():
        raise ValueError("No DEM coverage in this viewport")
    values = np.asarray(dem)[valid]
    return float(values.min()), float(values.max()), float(valid.mean())


def terrarium_rgb(elevations):
    """Encode metres in the MapLibre Terrarium format, preserving negatives."""
    values = np.asarray(elevations, dtype=np.float64)
    # Raster-dem has no nodata representation. Outside surveyed coverage is
    # a flat zero-metre background, NOT a measurement included in statistics.
    values = np.where(np.isfinite(values), values, 0)
    encoded = np.floor(np.clip(values + 32768, 0, 65535 + 255 / 256) * 256).astype(np.uint32)
    return np.stack(((encoded >> 16) & 255, (encoded >> 8) & 255, encoded & 255), axis=-1).astype(np.uint8)


class TerrainTiles:
    """Small, viewport-scoped DEM tile source used by the private Chromium page.

    Reprojects the actual selected DEM into Web Mercator on demand, so the
    texture/raster pixel values can never be mistaken for terrain elevations.
    """
    WORLD = 20037508.342789244

    def __init__(self, dem, info):
        from affine import Affine
        from rasterio.warp import transform_bounds
        from collections import OrderedDict
        self.dem = np.asarray(dem, dtype="float32")
        self.crs = info["crs"]
        h, w = self.dem.shape
        self.transform = Affine(*info["transform"]) * Affine.scale(info["window"][2]/w, info["window"][3]/h)
        self.bounds = list(transform_bounds(self.crs, "EPSG:4326", *info["bounds"], densify_pts=21))
        l, b, r, t = transform_bounds(self.crs, "EPSG:3857", *info["bounds"], densify_pts=21)
        spacing = max((r-l)/w, (t-b)/h, 1)
        self.maxzoom = max(0, min(16, int(np.ceil(np.log2(2*self.WORLD/(256*spacing))))))
        self.cache = OrderedDict()

    def png(self, z, x, y):
        from rasterio.warp import reproject, Resampling
        from rasterio.transform import from_bounds
        from PIL import Image
        import io
        if not (0 <= z <= self.maxzoom and 0 <= x < 2**z and 0 <= y < 2**z):
            raise ValueError("Invalid terrain tile coordinate")
        key = z, x, y
        if key in self.cache:
            self.cache.move_to_end(key)
            return self.cache[key]
        step = 2*self.WORLD / 2**z
        left, top = -self.WORLD+x*step, self.WORLD-y*step
        dest = np.full((256,256), np.nan, dtype="float32")
        reproject(self.dem, dest, src_transform=self.transform, src_crs=self.crs,
                  src_nodata=np.nan, dst_transform=from_bounds(left,top-step,left+step,top,256,256),
                  dst_crs="EPSG:3857", dst_nodata=np.nan, resampling=Resampling.bilinear)
        buf = io.BytesIO()
        Image.fromarray(terrarium_rgb(dest), "RGB").save(buf, format="PNG")
        data = buf.getvalue()
        self.cache[key] = data
        if len(self.cache) > 96:
            self.cache.popitem(last=False)
        return data


class RasterTerrainTiles(TerrainTiles):
    """Native local/S3 DEM windows, rather than a resampled science overview.

    GDAL performs bounded target-tile reads in Python; the Chromium page only
    receives encoded terrain pixels and never sees the DEM path or credentials.
    """
    def __init__(self, path, resolution="Adaptive"):
        import rasterio
        from rasterio.warp import transform_bounds
        from collections import OrderedDict
        self.path = path
        with rasterio.open(path) as src:
            if not src.crs:
                raise ValueError("The elevation raster needs a valid CRS")
            self.bounds = list(transform_bounds(src.crs, "EPSG:4326", *src.bounds, densify_pts=21))
            l,b,r,t = transform_bounds(src.crs, "EPSG:3857", *src.bounds, densify_pts=21)
            spacing = max((min(r,self.WORLD)-max(l,-self.WORLD))/src.width,
                          (min(t,self.WORLD)-max(b,-self.WORLD))/src.height, .01)
        cap = {"Coarse": 10, "Adaptive": 16, "Detailed": 19}.get(resolution,16)
        self.maxzoom = max(0, min(cap, int(np.ceil(np.log2(2*self.WORLD/(256*spacing))))))
        self.cache = OrderedDict()

    def png(self, z, x, y):
        import rasterio
        from rasterio.transform import from_bounds
        from rasterio.vrt import WarpedVRT
        from rasterio.enums import Resampling
        from PIL import Image
        import io
        if not (0 <= z <= self.maxzoom and 0 <= x < 2**z and 0 <= y < 2**z):
            raise ValueError("Invalid terrain tile coordinate")
        key = z,x,y
        if key in self.cache:
            self.cache.move_to_end(key)
            return self.cache[key]
        step = 2*self.WORLD/2**z
        left, top = -self.WORLD+x*step, self.WORLD-y*step
        with rasterio.open(self.path) as src:
            with WarpedVRT(src, crs="EPSG:3857",
                           transform=from_bounds(left,top-step,left+step,top,256,256),
                           width=256, height=256, dtype="float32",
                           nodata=float("nan"), resampling=Resampling.bilinear) as vrt:
                dest = vrt.read(1, masked=True).filled(np.nan)
        buf = io.BytesIO()
        Image.fromarray(terrarium_rgb(dest), "RGB").save(buf, format="PNG")
        self.cache[key] = buf.getvalue()
        if len(self.cache) > 96:
            self.cache.popitem(last=False)
        return self.cache[key]
