"""Public elevation tiles and user-supplied DEM sources."""
from pathlib import Path
import math
import os
import tempfile
from urllib.request import Request, urlopen

CATALOG = {
    "Auto": "Adaptive public Terrarium elevation tiles",
    "Terrarium": "Public AWS elevation mosaic, mixed source resolution",
    "Copernicus GLO-30": "30 m; supply downloaded GeoTIFF",
    "Copernicus GLO-90": "90 m; supply downloaded GeoTIFF",
    "NASA SRTM": "30 m; supply downloaded GeoTIFF",
    "NASADEM": "30 m; supply downloaded GeoTIFF",
    "ALOS AW3D30": "30 m; supply downloaded GeoTIFF",
    "ASTER GDEM V3": "30 m; supply downloaded GeoTIFF",
    "FABDEM": "30 m; check license; supply GeoTIFF",
    "MERIT DEM": "90 m; check license; supply GeoTIFF",
    "GMTED2010": "250–1000 m; supply GeoTIFF",
    "ETOPO 2022": "15 arc seconds; supply GeoTIFF",
    "GEBCO": "15 arc seconds; supply GeoTIFF",
    "ArcticDEM": "Regional; supply GeoTIFF",
    "REMA": "Antarctica; supply GeoTIFF",
    "USGS 3DEP": "United States; supply GeoTIFF",
    "Custom S3 DEM": "Authenticated S3 URI",
    "Local GeoTIFF": "Local elevation raster in metres",
}
WORLD = 20037508.342789244

def public_dem(info, shape, resolution="Adaptive"):
    import numpy as np
    from PIL import Image
    from affine import Affine
    from rasterio.transform import from_bounds
    from rasterio.warp import transform_bounds, reproject, Resampling
    h,w = shape
    l,b,r,t = transform_bounds(info["crs"], "EPSG:3857", *info["bounds"], densify_pts=21)
    l,b,r,t = max(-WORLD,l),max(-WORLD,b),min(WORLD,r),min(WORLD,t)
    if r<=l or t<=b:
        raise ValueError("Viewport outside public DEM coverage")
    spacing=max((r-l)/w,(t-b)/h)
    z=max(0,min(12,int(math.ceil(math.log2(2*WORLD/(256*spacing))))))
    if resolution=="Coarse": z=max(0,z-2)
    if resolution=="Detailed": z=min(12,z+1)
    while True:
        n=2**z
        step=2*WORLD/n
        x0=max(0,int((l+WORLD)/step)); x1=min(n-1,int((r+WORLD)/step))
        y0=max(0,int((WORLD-t)/step)); y1=min(n-1,int((WORLD-b)/step))
        if (x1-x0+1)*(y1-y0+1)<=16 or z==0: break
        z-=1
    cache=Path(os.environ.get("XDG_CACHE_HOME",str(Path.home()/".cache")))/"tui-platform"/"dem"/"terrarium"
    mosaic=np.full(((y1-y0+1)*256,(x1-x0+1)*256),np.nan,dtype="float32")
    from concurrent.futures import ThreadPoolExecutor
    def read_tile(coord):
        x,y = coord
        path=cache/str(z)/str(x)/(str(y)+".png")
        if not path.exists():
            req=Request(f"https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png",headers={"User-Agent":"tui-platform/terrain"})
            with urlopen(req,timeout=12) as response:
                data=response.read(1048577)
            if len(data)>1048576: raise ValueError("Elevation tile too large")
            import io
            with Image.open(io.BytesIO(data)) as im:
                if im.size!=(256,256): raise ValueError("Invalid elevation tile")
                im.load()
            path.parent.mkdir(parents=True,exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as tmp:
                tmp.write(data); name=tmp.name
            os.replace(name,path)
        with Image.open(path) as im:
            rgb=np.asarray(im.convert("RGB"),dtype="float32")
        elevation=rgb[:,:,0]*256+rgb[:,:,1]+rgb[:,:,2]/256-32768
        return x, y, elevation
    jobs=[(x,y) for y in range(y0,y1+1) for x in range(x0,x1+1)]
    with ThreadPoolExecutor(max_workers=min(4,len(jobs))) as pool:
        for x,y,elevation in pool.map(read_tile,jobs):
            mosaic[(y-y0)*256:(y-y0+1)*256,(x-x0)*256:(x-x0+1)*256]=elevation
    src=from_bounds(-WORLD+x0*step,WORLD-(y1+1)*step,-WORLD+(x1+1)*step,WORLD-y0*step,mosaic.shape[1],mosaic.shape[0])
    dst=Affine(*info["transform"])*Affine.scale(info["window"][2]/w,info["window"][3]/h)
    out=np.full(shape,np.nan,dtype="float32")
    reproject(mosaic,out,src_transform=src,src_crs="EPSG:3857",dst_transform=dst,dst_crs=info["crs"],src_nodata=np.nan,dst_nodata=np.nan,resampling=Resampling.bilinear)
    return out, f"Terrarium z{z} | mixed-source elevation"
