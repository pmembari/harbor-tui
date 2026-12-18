"""Optional footprint map using the existing GeoKit browser runtime."""
import math
import atexit
from concurrent.futures import ThreadPoolExecutor
from ..aws import maplibre_view
from ..aws.public_terrain import terrain_origin, public_source
from ..aws.terrain_camera import stac_terrain_camera
from ..shared.map_frame import PREVIEW_RATIO, presentation_image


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


def render(data, mode, zoom, bearing, center, size, fit=False, fraction=1.0, pitch=55, exaggeration=2, aoi=None, texture=None, basemap_position="below", basemap_opacity=1.0, preview=False):
    # Keep the OSM context visible for polar items; Web Mercator ends at 85.05 degrees.
    points = coordinates(data)
    try:
        if mode == "2D":
            from ..stac_tiles import render as render_tiles
            return render_tiles(data, zoom, bearing, center, size, fit, fraction, points)
        args = (data, mode, zoom, bearing, center, size, fit, fraction, pitch, exaggeration, aoi, texture, basemap_position, basemap_opacity, preview)
        return _cached_render(*args)
    except Exception as exc:
        from ..shared.runtime_logs import record_exception
        message = record_exception("STAC", "Rendering map", exc)
        image = local_footprint(data, size, zoom, fit, center, fraction)
        image.info["render_error"] = f"{type(exc).__name__}: {message[:240]}"
        return image


# Browser objects belong to one worker thread; reuse the headless page and
# GPU/CPU render context rather than starting Chromium on each checkbox click.
_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="stac-maplibre")
_session = None
_loaded_textures = set()
_frame_sequence = 0
_frame_state = None


def _close():
    global _session, _frame_state
    _frame_state = None
    _loaded_textures.clear()
    if _session:
        driver, browser, _ = _session
        _session = None
        try:
            browser.close()
        finally:
            driver.stop()


def release():
    _executor.submit(_close).result(timeout=10)


@atexit.register
def _shutdown():
    try:
        _executor.submit(_close).result(timeout=3)
    except RuntimeError:
        pass


def _cached_render(data, mode, zoom, bearing, center, size, fit, fraction, pitch,
                   exaggeration, aoi, texture=None, basemap_position="below", basemap_opacity=1.0, preview=False):
    # No screenshot or private band pixels written to the disk cache.
    return _executor.submit(_render, data, mode, zoom, bearing, center, size, fit,
        fraction, pitch, exaggeration, aoi, texture, basemap_position, basemap_opacity, preview).result()


_INIT = """a => {
 window.demError=false;
 window.geokitRenderSerial=0;
 window.mapPixelRatio=a.pixelRatio;
 window.stacReady=false;
 window.map = new maplibregl.Map({container:'map',renderWorldCopies:false,pixelRatio:a.pixelRatio,
   ...a.camera,minZoom:-2,maxPitch:75,maxTileCacheSize:128,maxTileCacheZoomLevels:5,fadeDuration:0,
   canvasContextAttributes:{preserveDrawingBuffer:true},style:{version:8,projection:{type:a.projection},sources:{
    dem:a.dem,relief:a.dem,
    osm:{type:'raster',tiles:['https://tile.openstreetmap.org/{z}/{x}/{y}.png'],tileSize:256,maxzoom:19,attribution:'© OpenStreetMap contributors'},
    foot:{type:'geojson',data:{type:'FeatureCollection',features:[]}}},
    layers:[{id:'osm',type:'raster',source:'osm',paint:{'raster-fade-duration':0}},
    {id:'terrain-relief',type:'hillshade',source:'relief',minzoom:5,
      paint:{'hillshade-exaggeration':0.65,'hillshade-shadow-color':'#252525','hillshade-highlight-color':'#ffffff',
      'hillshade-accent-color':'#555555','hillshade-illumination-direction':315,'hillshade-illumination-anchor':'map'}},
    {id:'fill',type:'fill',source:'foot',filter:['==','$type','Polygon'],paint:{'fill-color':'#00d9ff','fill-opacity':0.15}},
    {id:'line',type:'line',source:'foot',filter:['in','$type','Polygon','LineString'],paint:{'line-color':'#00d9ff','line-width':2}},
    {id:'point',type:'circle',source:'foot',filter:['==','$type','Point'],paint:{'circle-color':'#ffce54','circle-radius':5}}]}});
 window.stacTextures=new Map();
 map.on('render',()=>{window.geokitRenderSerial++;});
 map.on('error',e=>{if(e.sourceId==='dem'||e.sourceId==='relief'||String(e.error||'').includes('terrarium'))window.demError=true;});
 map.once('style.load',()=>{
   map.setProjection({type:a.projection});
   if(a.terrain)map.setTerrain({source:'dem',exaggeration:a.height});
   map.jumpTo(a.camera);
   window.stacReady=true;
 });
}"""


_UPDATE = """a => {
 const key=JSON.stringify([a.camera,a.projection,a.terrain,a.height]);
 if(typeof map.setPixelRatio==='function' && window.mapPixelRatio!==a.pixelRatio){
   map.setPixelRatio(a.pixelRatio);window.mapPixelRatio=a.pixelRatio;
 }
 const cameraChanged=key!==window.cameraKey || a.resized;
 const footprintKey=JSON.stringify(a.data);
 if(window.footprintKey!==footprintKey){
   map.getSource('foot').setData(a.data);window.footprintKey=footprintKey;
 }
 if(cameraChanged){
   window.demError=false;
   const terrain=map.getTerrain();
   if(!a.terrain && terrain)map.setTerrain(null);
   if((map.getProjection()?.type ?? 'mercator')!==a.projection)map.setProjection({type:a.projection});
   if(a.terrain && (!terrain || terrain.exaggeration!==a.height))map.setTerrain({source:'dem',exaggeration:a.height});
   map.jumpTo(a.camera);
   map.setLayoutProperty('terrain-relief','visibility',a.terrain?'visible':'none');
   window.cameraKey=key;
 }
 const ids=new Set(a.textures.map(t=>t.id));
 let changed=false;
 for(const id of Array.from(stacTextures.keys())){
   if(!ids.has(id)){map.removeLayer(id);map.removeSource(id);stacTextures.delete(id);changed=true;}
 }
 for(const t of a.textures){
   if(!stacTextures.has(t.id)){
     map.addSource(t.id,{type:'image',url:t.url,coordinates:t.coordinates});
     map.addLayer({id:t.id,type:'raster',source:t.id,paint:{'raster-opacity':t.opacity}},'fill');
     stacTextures.set(t.id,true);changed=true;
   }
   if(map.getPaintProperty(t.id,'raster-opacity')!==t.opacity)map.setPaintProperty(t.id,'raster-opacity',t.opacity);
 }
 const order=JSON.stringify([a.textures.map(t=>t.id),a.position,a.opacity]);
 if(order!==window.layerOrder){
   map.setLayoutProperty('osm','visibility',a.position==='hidden'?'none':'visible');
   map.setPaintProperty('osm','raster-opacity',a.opacity);
   if(a.position==='below')map.moveLayer('osm','fill');
   for(const t of a.textures)map.moveLayer(t.id,'fill');
   if(a.position==='above')map.moveLayer('osm','fill');
   map.moveLayer('terrain-relief','fill');
   window.layerOrder=order;
 }
 return {wait:cameraChanged||changed};
}"""


def _render(data, mode, zoom, bearing, center, size, fit=False, fraction=1.0,
            pitch=55, exaggeration=2, aoi=None, texture=None, basemap_position="below",
            basemap_opacity=1.0, preview=False):
    global _session, _frame_sequence, _frame_state
    pixel_ratio = PREVIEW_RATIO if preview else 1.
    camera, projection, percent = stac_terrain_camera(
        coordinates(data), size, fraction * 100, pitch, bearing, center, fit)
    terrain = projection == "mercator"
    origin = terrain_origin()
    if _session is None:
        maplibre_view.ensure_runtime()
    from playwright.sync_api import sync_playwright
    try:
        if _session is None:
            driver = sync_playwright().start()
            browser = None
            try:
                browser = maplibre_view.launch_map_browser(driver)
                page = browser.new_page(viewport={"width":size[0],"height":size[1]})
                page.goto(origin + "/")
                page.set_content('<style>body{margin:0;background:#050914}#map{width:100vw;height:100vh}</style><div id="map"></div>')
                page.add_style_tag(url="https://unpkg.com/maplibre-gl@5.16.0/dist/maplibre-gl.css")
                page.add_script_tag(url="https://unpkg.com/maplibre-gl@5.16.0/dist/maplibre-gl.js")
                page.evaluate(_INIT, {"camera":camera,"projection":projection,"terrain":terrain,
                                     "height":exaggeration,"dem":public_source(origin),"pixelRatio":pixel_ratio})
                page.wait_for_function("window.stacReady",timeout=15000)
                _session = (driver,browser,page)
            except Exception:
                if browser:
                    browser.close()
                driver.stop()
                raise
        _, _, page = _session
        viewport = {"width":size[0],"height":size[1]}
        resized = page.viewport_size != viewport
        if resized:
            page.set_viewport_size(viewport)
        textures = texture or []
        if isinstance(textures, dict):
            textures = [{**textures, "id":"stac-raster", "opacity":textures.get("opacity", .8)}]
        payload = [t if t["id"] not in _loaded_textures else {"id":t["id"], "opacity":t["opacity"]} for t in textures]
        page.evaluate(_UPDATE, {"data":data,"camera":camera,"projection":projection,
            "terrain":terrain,"height":exaggeration,"resized":resized,"textures":payload,"pixelRatio":pixel_ratio,
            "position":basemap_position,"opacity":basemap_opacity})
        _loaded_textures.clear()
        _loaded_textures.update(t["id"] for t in textures)
        _frame_sequence += 1
        _frame_state = (_frame_sequence, percent, projection)
        page.evaluate(maplibre_view._NEXT_PAINT_JS)
        return _capture_frame(page, *_frame_state)
    except Exception:
        _close()
        raise


def _capture_frame(page, frame_id, percent, projection):
    from io import BytesIO
    from PIL import Image
    import base64
    state = page.evaluate(maplibre_view._CAPTURE_STATE_JS)
    try:
        raw = base64.b64decode(page.evaluate(maplibre_view._CANVAS_JPEG_JS), validate=True) if projection == "mercator" else page.screenshot(type="jpeg", quality=82)
    except Exception:
        raw = page.screenshot(type="jpeg", quality=82)
    image = Image.open(BytesIO(raw)).convert("RGB")
    state.update(frame_id=frame_id, percent=percent)
    image.info.update(camera_center=state["center"], camera_zoom=state["zoom"],
                      camera_percent=percent, terrain_camera=state)
    return presentation_image(image, state.get("viewport") or image.size, state.get("pixel_ratio",1) < 1)


def refresh_capture(frame_id):
    """Refine the displayed camera without queuing a fresh navigation render."""
    return _executor.submit(_refresh_capture, frame_id).result()


def _refresh_capture(frame_id):
    if not _session or not _frame_state or _frame_state[0] != frame_id:
        return None
    return _capture_frame(_session[2], *_frame_state)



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
