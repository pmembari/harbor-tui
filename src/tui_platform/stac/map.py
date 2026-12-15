"""Optional footprint map using the existing GeoKit browser runtime."""
import math
import hashlib
import json
import os
from pathlib import Path
import tempfile
from ..aws import maplibre_view


def footprints(doc):
    features = doc.get("features", doc.get("collections", [doc]))
    result = []
    for item in features[:150]:
        if not isinstance(item, dict):
            continue
        geometry = item.get("geometry")
        if geometry:
            result.append({"type": "Feature", "geometry": geometry, "properties": {}})
            continue
        boxes = item.get("extent", {}).get("spatial", {}).get("bbox", [])
        props = item.get("properties", {})
        projected = props.get("proj:geometry")
        crs = props.get("proj:code") or props.get("proj:epsg") or props.get("proj:wkt2")
        if not boxes and not item.get("bbox") and projected and crs:
            from pyproj import Transformer
            transform = Transformer.from_crs(crs, "EPSG:4326", always_xy=True)
            def convert(c):
                if isinstance(c[0], (int, float)):
                    return list(transform.transform(c[0], c[1]))
                return [convert(v) for v in c]
            result.append({"type":"Feature","properties":{},"geometry":{"type":projected["type"],"coordinates":convert(projected["coordinates"])}})
            continue
        if item.get("bbox"):
            boxes = [item["bbox"]]
        for box in boxes:
            if len(box) not in (4, 6):
                continue
            a,b,c,d = box[0],box[1],box[len(box)//2],box[len(box)//2+1]
            if not all(isinstance(v,(int,float)) and math.isfinite(v) for v in (a,b,c,d)):
                continue
            for west,east in ([(a,c)] if a<=c else [(a,180),(-180,c)]):
                result.append({"type":"Feature","properties":{},"geometry":{"type":"Polygon","coordinates":[[[west,b],[east,b],[east,d],[west,d],[west,b]]]}})
    return {"type":"FeatureCollection","features":result}


def render(data, mode, zoom, bearing, center, size, fit=False, fraction=1.0, pitch=55, exaggeration=2, aoi=None, texture=None):
    # Keep the OSM context visible for polar items; Web Mercator ends at 85.05 degrees.
    points = coordinates(data)
    try:
        if mode == "2D":
            from ..stac_tiles import render as render_tiles
            return render_tiles(data, zoom, bearing, center, size, fit, fraction, points)
        args = (data, mode, zoom, bearing, center, size, fit, fraction, pitch, exaggeration, aoi, texture)
        return _cached_render(*args)
    except Exception as exc:
        image = local_footprint(data, size, zoom, fit, center, fraction)
        image.info["render_error"] = f"{type(exc).__name__}: {str(exc)[:240]}"
        return image


def _cached_render(data, mode, zoom, bearing, center, size, fit, fraction, pitch, exaggeration, aoi, texture=None):
    from PIL import Image
    root = Path(os.environ.get("XDG_CACHE_HOME") or Path.home()/".cache") / "tui-platform" / "stac-frames"
    key = hashlib.sha256(json.dumps([4,data,mode,zoom,bearing,center,size,fit,pitch,exaggeration,aoi,texture], sort_keys=True).encode()).hexdigest()
    directory = root / key
    percent = max(1,min(100,round(fraction*100)))
    path = directory / f"{percent:03d}.png"
    def read():
        with Image.open(path) as cached:
            image = cached.convert("RGB")
        grid = path.with_suffix(".json")
        if grid.exists():
            image.info["aoi_grid"] = json.loads(grid.read_text())
        return image
    try:
        return read()
    except (OSError, ValueError):
        pass
    directory.mkdir(parents=True, exist_ok=True)
    return maplibre_view._executor.submit(_render, data,mode,zoom,bearing,center,size,fit,percent/100,pitch,exaggeration,aoi,directory,texture).result()




def _render(data, mode, zoom, bearing, center, size, fit=False, fraction=1.0, pitch=55, exaggeration=2, aoi=None, cache_dir=None, texture=None):
    # A separate page avoids modifying the S3 raster camera or layers.
    maplibre_view.ensure_runtime()
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--enable-webgl","--ignore-gpu-blocklist"])
        try:
            page = browser.new_page(viewport={"width":size[0],"height":size[1]})
            import random
            import base64
            from PIL import Image, ImageDraw
            from io import BytesIO
            sky = Image.new("RGB", tuple(size), "#050914")
            if mode == "3D":
                rng = random.Random(42)
                draw = ImageDraw.Draw(sky)
                for _ in range(max(100, size[0]*size[1]//1200)):
                    x,y = rng.randrange(size[0]),rng.randrange(size[1])
                    shade = rng.randint(90,230)
                    draw.point((x,y), fill=(shade,shade, min(255,shade+20)))
            buffer = BytesIO()
            sky.save(buffer, format="PNG")
            uri = base64.b64encode(buffer.getvalue()).decode()
            page.set_content('<style>body{margin:0;background:#050914 url(data:image/png;base64,'+uri+') center/cover no-repeat}#map{width:100vw;height:100vh;background:transparent}canvas{background:transparent!important}</style><div id="map"></div>')
            page.add_style_tag(url="https://unpkg.com/maplibre-gl@5.16.0/dist/maplibre-gl.css")
            page.add_script_tag(url="https://unpkg.com/maplibre-gl@5.16.0/dist/maplibre-gl.js")
            page.evaluate("""a => {
              window.map = new maplibregl.Map({container:'map',renderWorldCopies:false,center:a.center,zoom:a.zoom,bearing:a.bearing,minZoom:-2,pitch:a.mode==='3D'?a.pitch:0,style:{version:8,sources:{dem:{type:'raster-dem',url:'https://tiles.mapterhorn.com/tilejson.json',encoding:'terrarium'},sat:{type:'raster',tiles:[a.mode==='2D'?'https://tile.openstreetmap.org/{z}/{x}/{y}.png':'https://tiles.maps.eox.at/wmts/1.0.0/s2cloudless-2020_3857/default/g/{z}/{y}/{x}.jpg'],tileSize:256,maxzoom:a.mode==='2D'?19:14,attribution:a.mode==='2D'?'© OpenStreetMap contributors':'EOX Sentinel-2 cloudless'},foot:{type:'geojson',data:a.data}},layers:[{id:'sat',type:'raster',source:'sat'},{id:'fill',type:'fill',source:'foot',filter:['==','$type','Polygon'],paint:{'fill-color':'#00d9ff','fill-opacity':0.25}},{id:'line',type:'line',source:'foot',filter:['in','$type','Polygon','LineString'],paint:{'line-color':'#00d9ff','line-width':2}},{id:'point',type:'circle',source:'foot',filter:['==','$type','Point'],paint:{'circle-color':'#ffce54','circle-radius':5}}]}});
              map.on('load',()=>{
                if(a.mode==='3D'){map.setProjection({type:'mercator'});if(typeof map.setSky==='function')map.setSky({'sky-color':'rgba(0,0,0,0)','horizon-color':'rgba(0,0,0,0)','fog-color':'rgba(0,0,0,0)','atmosphere-blend':0});}
                if(a.fit && a.data.features.length){
                  const bounds=new maplibregl.LngLatBounds();
                  function walk(c){if(!Array.isArray(c))return;if(typeof c[0]==='number'&&typeof c[1]==='number')bounds.extend([c[0],Math.max(-85.05112878,Math.min(85.05112878,c[1]))]);else c.forEach(walk);}
                  a.data.features.forEach(f=>walk(f.geometry.coordinates));
                  if(!bounds.isEmpty()){if(bounds.getEast()-bounds.getWest()>359 && bounds.getNorth()-bounds.getSouth()>170)map.jumpTo({center:[0,0],zoom:0});else map.fitBounds(bounds,{padding:24,maxZoom:17,duration:0});}
                }
                window.baseZoom=map.getZoom();
                map.jumpTo({zoom:Math.max(-2,window.baseZoom+Math.log2(a.fraction))});
                if(a.mode==='3D')map.setTerrain({source:'dem',exaggeration:a.exaggeration});
                if(a.texture){map.addSource('stac-raster',{type:'image',url:a.texture.url,coordinates:a.texture.coordinates});map.addLayer({id:'stac-raster',type:'raster',source:'stac-raster',paint:{'raster-opacity':a.texture.opacity===undefined?0.8:a.texture.opacity}},'fill');}
                const pts=a.aoi||[];
                const features=pts.map(p=>({type:'Feature',properties:{},geometry:{type:'Point',coordinates:p}}));
                if(pts.length>=2)features.push({type:'Feature',properties:{},geometry:pts.length>=3?{type:'Polygon',coordinates:[[...pts,pts[0]]]}:{type:'LineString',coordinates:pts}});
                map.addSource('aoi',{type:'geojson',data:{type:'FeatureCollection',features}});
                map.addLayer({id:'aoi-fill',type:'fill',source:'aoi',filter:['==','$type','Polygon'],paint:{'fill-color':'#ffb347','fill-opacity':0.2}});
                map.addLayer({id:'aoi-line',type:'line',source:'aoi',filter:['in','$type','Polygon','LineString'],paint:{'line-color':'#ffb347','line-width':3}});
                map.addLayer({id:'aoi-point',type:'circle',source:'aoi',filter:['==','$type','Point'],paint:{'circle-color':'#ffb347','circle-radius':4}});
                window.stacReady=true;
              });
            }""",{"data":data,"mode":mode,"zoom":zoom,"bearing":bearing,"center":center,"fit":fit,"fraction":fraction,"pitch":pitch,"exaggeration":exaggeration,"aoi":aoi or [],"texture":texture})
            page.wait_for_function("window.stacReady",timeout=15000)
            from PIL import Image
            from io import BytesIO
            def capture():
                image = Image.open(BytesIO(page.screenshot())).convert("RGB")
                if mode == "2D":
                    image.info["aoi_grid"] = page.evaluate("""() => Array.from({length:101},(_,y)=>Array.from({length:101},(_,x)=>{
                        const c=map.getCanvas(), p=map.unproject([x*c.clientWidth/100,y*c.clientHeight/100]);
                        return Number.isFinite(p.lng)&&Number.isFinite(p.lat)&&Math.abs(p.lat)<=90?[p.lng,p.lat]:null;
                    }))""")
                return image
            if cache_dir is None:
                return capture()
            requested = max(1,min(100,round(fraction*100)))
            selected = None
            for percent in [requested]:
                path = cache_dir / f"{percent:03d}.png"
                if path.exists() and percent != requested:
                    continue
                page.evaluate("""a => {
                    map.jumpTo({zoom:Math.max(-2,window.baseZoom+Math.log2(a.percent/100))});
                    if(a.mode==='3D')map.setTerrain({source:'dem',exaggeration:a.height});
                }""", {"percent":percent,"mode":mode,"height":exaggeration})
                page.wait_for_function("map.loaded() && map.areTilesLoaded()",timeout=12000)
                page.wait_for_timeout(150)
                if mode == "3D" and not page.evaluate("Boolean(map.getTerrain() && map.isSourceLoaded('dem') && Number.isFinite(map.queryTerrainElevation(map.getCenter())))"):
                    raise RuntimeError("DEM elevation unavailable at map center")
                image = capture()
                if "aoi_grid" in image.info:
                    path.with_suffix(".json").write_text(json.dumps(image.info["aoi_grid"]))
                temporary = path.with_suffix(".tmp")
                image.save(temporary, format="PNG")
                temporary.replace(path)
                if percent == requested:
                    selected = image
            return selected
        finally:
            browser.close()


def coordinates(data):
    def walk(value):
        if isinstance(value, (list, tuple)):
            if len(value) >= 2 and all(isinstance(v, (int, float)) for v in value[:2]):
                if all(math.isfinite(v) for v in value[:2]):
                    yield tuple(value[:2])
            else:
                for child in value:
                    yield from walk(child)
    return [p for f in data.get("features", []) for p in walk(f.get("geometry", {}).get("coordinates", []))]


def local_footprint(data, size, zoom=1, fit=True, center=(0, 0), fraction=1.0):
    from PIL import Image, ImageDraw
    image = Image.new("RGB", size, "#263d50")
    draw = ImageDraw.Draw(image)
    points = coordinates(data)
    if not points:
        draw.text((12, 12), "No geographic footprint", fill="white")
        return image
    # Unwrap longitudes around the first coordinate, including the dateline.
    anchor = points[0][0]
    def unwrap(x):
        return anchor + (x-anchor+180)%360-180
    global_extent = max(x for x,y in points)-min(x for x,y in points)>=359.99 and max(y for x,y in points)-min(y for x,y in points)>170
    polar = not global_extent and any(abs(y)>85 for x,y in points)
    sign = -1 if sum(y for x,y in points)<0 else 1
    def project(p):
        x,y = p[:2]
        if polar:
            radius = 90-sign*y
            angle = math.radians(x-anchor)
            return radius*math.sin(angle), -sign*radius*math.cos(angle)
        return (x if global_extent else unwrap(x)), y
    projected = [project(p) for p in points]
    xs, ys = zip(*projected)
    cx, cy = (min(xs)+max(xs))/2, (min(ys)+max(ys))/2
    w,h = size
    scale = min(max(1,w-48)/max(max(xs)-min(xs),0.001),max(1,h-64)/max(max(ys)-min(ys),0.001))
    scale *= fraction
    if not fit:
        scale *= 2**max(-4,min(4,zoom-1))
    def pixel(p):
        x,y = project(p)
        return (w/2+(x-cx)*scale,h/2-(y-cy)*scale)
    def shape(kind, coords):
        if kind == "Polygon":
            for ring in coords:
                if len(ring)>=3:
                    draw.polygon([pixel(p) for p in ring],fill="#316d80",outline="#55eaff",width=3)
        elif kind == "MultiPolygon":
            for polygon in coords:
                shape("Polygon",polygon)
        elif kind == "LineString":
            if len(coords)>1:
                draw.line([pixel(p) for p in coords],fill="#55eaff",width=3)
        elif kind == "Point":
            x,y=pixel(coords)
            draw.ellipse((x-4,y-4,x+4,y+4),fill="#ffce54")
    for f in data.get("features",[]):
        g=f.get("geometry") or {}
        shape(g.get("type"),g.get("coordinates",[]))
    draw.text((10,8),"Polar footprint (local projection)" if polar else "Footprint (offline basemap fallback)",fill="white")
    draw.text((10,h-18),"STAC geometry | no satellite imagery",fill="white")
    return image
