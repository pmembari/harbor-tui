"""Orthographic Earth view with georeferenced raster draping."""
import numpy as np

def world_texture():
    from PIL import Image
    from pathlib import Path
    from urllib.request import Request, urlopen
    import os, tempfile, io
    root=Path(os.environ.get("XDG_CACHE_HOME",str(Path.home()/".cache")))/"tui-platform"/"earth"
    root.mkdir(parents=True,exist_ok=True)
    path=root/"blue-marble.jpg"
    if not path.exists():
        url="https://gibs.earthdata.nasa.gov/wms/epsg4326/best/wms.cgi?SERVICE=WMS&REQUEST=GetMap&VERSION=1.1.1&LAYERS=BlueMarble_ShadedRelief_Bathymetry&STYLES=&SRS=EPSG:4326&BBOX=-180,-90,180,90&WIDTH=2048&HEIGHT=1024&FORMAT=image/jpeg"
        with urlopen(Request(url,headers={"User-Agent":"tui-platform/earth"}),timeout=20) as response:
            data=response.read(8388609)
        if len(data)>8388608: raise ValueError("Earth texture exceeds budget")
        with Image.open(io.BytesIO(data)) as im:
            im.verify()
        with tempfile.NamedTemporaryFile(dir=root,delete=False) as f:
            f.write(data); name=f.name
        os.replace(name,path)
    with Image.open(path) as im:
        return np.asarray(im.convert("RGB"))

def render_globe(info, pixels, texture, azimuth=0, pitch=0, zoom=1, center=None):
    from PIL import Image
    from rasterio.warp import transform_bounds
    from pyproj import Transformer
    from affine import Affine
    h,w=pixels.shape
    bounds=transform_bounds(info["crs"],"EPSG:4326",*info["bounds"],densify_pts=21)
    lon,lat=center if center is not None else ((bounds[0]+bounds[2])/2,(bounds[1]+bounds[3])/2)
    lon=np.radians(lon+azimuth); lat=np.radians(np.clip(lat+pitch,-89,89))
    radius=max(1,min(h,w)*.47*zoom)
    yy,xx=np.indices((h,w),dtype=np.float32)
    x=(xx-(w-1)/2)/radius; y=((h-1)/2-yy)/radius
    visible=x*x+y*y<=1
    x=x[visible]; y=y[visible]; z=np.sqrt(np.maximum(0,1-x*x-y*y))
    phi=np.arcsin(np.clip(y*np.cos(lat)+z*np.sin(lat),-1,1))
    lam=lon+np.arctan2(x,z*np.cos(lat)-y*np.sin(lat))
    lons=(np.degrees(lam)+180)%360-180; lats=np.degrees(phi)
    earth=world_texture()
    tx=np.clip(((lons+180)/360*earth.shape[1]).astype(int),0,earth.shape[1]-1)
    ty=np.clip(((90-lats)/180*earth.shape[0]).astype(int),0,earth.shape[0]-1)
    rgb=earth[ty,tx].copy()
    tr=Transformer.from_crs("EPSG:4326",info["crs"],always_xy=True)
    gx,gy=tr.transform(lons,lats)
    inv=~Affine(*info["transform"])
    px,py=inv*(gx,gy)
    sx=px*w/info["window"][2]; sy=py*h/info["window"][3]
    inside=np.isfinite(sx)&np.isfinite(sy)&(sx>=0)&(sx<w)&(sy>=0)&(sy<h)
    ids=np.flatnonzero(inside)
    ix=sx[ids].astype(int); iy=sy[ids].astype(int)
    arr=np.ma.asarray(pixels)
    valid=~np.ma.getmaskarray(arr)[iy,ix]&np.isfinite(arr.data[iy,ix])
    ids=ids[valid]; ix=ix[valid]; iy=iy[valid]
    colors=np.asarray(texture.convert("RGB"))
    rgb[ids]=(rgb[ids]*.2+colors[iy,ix]*.8).astype("uint8")
    out=np.full((h,w,3),[9,15,25],dtype="uint8")
    out[visible]=rgb
    return Image.fromarray(out)
