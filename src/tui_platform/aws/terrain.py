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
