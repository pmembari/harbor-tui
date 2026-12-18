"""Offscreen MapLibre renderer. Requires Playwright and Chromium."""
import base64
import io
import numpy as np
from PIL import Image

import sys
import subprocess
import importlib
from threading import Lock
from concurrent.futures import ThreadPoolExecutor
import hashlib
import atexit
from itertools import count
from urllib.parse import urlsplit
from .terrain import TerrainTiles, RasterTerrainTiles
from .terrain_camera import camera_for_view, pan_center, PUBLIC_DEM_MAXZOOM

_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="maplibre")
_session = {}
_frame_ids = count(1)

# MapLibre 5.16 can return no projection specification for its default
# Mercator projection, even immediately after setProjection({type:"mercator"}).
# Explicitly initialise the style and interpret missing metadata as Mercator.
_APPLY_CAMERA_JS = """a => {
                window.demError = false;
                const terrain = map.getTerrain();
                if (!a.terrain && terrain) map.setTerrain(null);
                if ((map.getProjection()?.type ?? "mercator") !== a.projection) map.setProjection({type:a.projection});
                if (a.terrain && (!terrain || terrain.exaggeration !== a.exaggeration)) {
                    map.setTerrain({source:'dem',exaggeration:a.exaggeration});
                }
                map.jumpTo(a.camera);
                map.setPaintProperty('science','raster-opacity',a.opacity);
                map.setLayoutProperty('terrain-relief','visibility','visible');
                map.setPaintProperty('terrain-relief','hillshade-exaggeration',0.65);
                if(a.changed) map.getSource('science').updateImage({url:a.uri,coordinates:a.corners});
            }"""

_CREATE_MAP_JS = """a => {
              window.map = new maplibregl.Map({container:'map',minZoom:-2,maxPitch:75,center:a.camera.center,zoom:a.camera.zoom,pitch:a.camera.pitch,bearing:a.camera.bearing,canvasContextAttributes:{preserveDrawingBuffer:true},style:{version:8,projection:{type:a.projection},sources:{
                satellite:{type:'raster',tiles:['https://tiles.maps.eox.at/wmts/1.0.0/s2cloudless-2020_3857/default/g/{z}/{y}/{x}.jpg'],tileSize:256,maxzoom:14,attribution:'Sentinel-2 cloudless 2020 by EOX'},
                dem:a.demSource,
                relief:a.demSource,
                science:{type:'image',url:a.uri,coordinates:a.corners}},layers:[{id:'satellite',type:'raster',source:'satellite'},{id:'science',type:'raster',source:'science',paint:{'raster-opacity':a.opacity,'raster-resampling':'nearest'}},{id:'terrain-relief',type:'hillshade',source:'relief',minzoom:5,layout:{visibility:'visible'},paint:{'hillshade-exaggeration':0.65,'hillshade-shadow-color':'#252525','hillshade-highlight-color':'#ffffff','hillshade-accent-color':'#555555','hillshade-illumination-direction':315,'hillshade-illumination-anchor':'map'}}]}});
              window.demError = false;
              map.on('error', e => {
                if (e.sourceId === 'dem' || e.sourceId === 'relief' ||
                    /elevation-tiles-prod|tui-terrain[.]invalid/.test(String(e.error || ''))) window.demError = true;
              });
              map.on('style.load',()=>{map.setProjection({type:a.projection});map.setSky({'sky-color':'rgba(0,0,0,0)','horizon-color':'rgba(0,0,0,0)','fog-color':'rgba(0,0,0,0)','atmosphere-blend':0});if(a.terrain) map.setTerrain({source:'dem',exaggeration:a.exaggeration});map.jumpTo(a.camera);});
            }"""

_CAPTURE_STATE_JS = """() => {
        const terrain = map.getTerrain();
        const ready = !!terrain && map.isSourceLoaded('dem') && !window.demError;
        const elevation = ready ? map.getCameraTargetElevation()/terrain.exaggeration : null;
        return {zoom:map.getZoom(), pitch:map.getPitch(), center:map.getCenter().toArray(),
            projection:(map.getProjection()?.type ?? "mercator"), terrain:!!terrain, ready,
            settled:map.areTilesLoaded() && !map.isMoving(), dem_error:!!window.demError, elevation:Number.isFinite(elevation) ? elevation : null};
    }"""

def _close():
    if _session:
        try:
            _session["browser"].close()
        finally:
            _session["playwright"].stop()
            _session.clear()

@atexit.register
def _shutdown():
    # Executor shutdown may already have occurred during interpreter exit.
    try:
        _executor.submit(_close).result(timeout=5)
    except RuntimeError:
        pass


_install_lock = Lock()

def ensure_runtime():
    """Install optional 3D dependencies only when requested."""
    with _install_lock:
        def install(*args):
            try:
                subprocess.run([sys.executable, "-m", *args], check=True,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                               text=True, timeout=600)
            except subprocess.CalledProcessError as exc:
                raise RuntimeError("3D setup failed: " + (exc.stdout or "")[-1500:]) from exc
        try:
            from playwright.sync_api import sync_playwright
        except ModuleNotFoundError:
            install("pip", "install", "playwright")
            importlib.invalidate_caches()
            from playwright.sync_api import sync_playwright
        from pathlib import Path
        with sync_playwright() as p:
            present = Path(p.chromium.executable_path).is_file()
        if not present:
            install("playwright", "install", "chromium")

def render(info, pixels, colors, mode="earth", pitch=70, bearing=0, opacity=.65, zoom_offset=0, center=None, viewport=None, vectors=None, exaggeration=2, dem=None, *, dem_path=None, resolution="Adaptive", fit=False):
    return _executor.submit(_render, info, pixels, colors, mode, pitch, bearing, opacity, zoom_offset, center, viewport, vectors, exaggeration, dem, dem_path, resolution, fit).result()

def _render(info, pixels, colors, mode, pitch, bearing, opacity, zoom_offset, center, viewport, vectors, exaggeration, dem, dem_path=None, resolution="Adaptive", fit=False):
    exaggeration = max(1, min(8, float(exaggeration)))
    if _session and (_session.get("dem") is not dem or _session.get("dem_path") != dem_path or _session.get("resolution") != resolution):
        # Keep a reusable browser while rotating/panning. Replace the source
        # only when the actual DEM or raster viewport changed.
        _close()
    if not _session:
        ensure_runtime()
    from playwright.sync_api import sync_playwright
    from rasterio.warp import transform_bounds
    from rasterio.transform import from_bounds
    from rasterio.warp import reproject, Resampling
    left,bottom,right,top = transform_bounds(info["crs"], "EPSG:4326", *info["bounds"])
    h,w = pixels.shape
    key = (id(pixels), repr(info["transform"]), repr(info["window"]), colors.size, hashlib.blake2b(colors.tobytes(),digest_size=16).digest())
    if _session.get("source_key") == key and _session.get("pixels") is pixels:
        uri, texture_digest = _session["source_data"]
    else:
        # Image source uses a geographic quadrilateral; warp to geographic grid first.
        from affine import Affine
        source = Affine(*info["transform"]) * Affine.scale(info["window"][2]/w,info["window"][3]/h)
        rgba = np.asarray(colors.convert("RGBA")).copy()
        rgba[:,:,3] = np.where(np.ma.getmaskarray(pixels) | ~np.isfinite(np.ma.getdata(pixels)),0,255)
        dest = np.zeros_like(rgba)
        for i in range(4):
            reproject(rgba[:,:,i],dest[:,:,i],src_transform=source,src_crs=info["crs"],dst_transform=from_bounds(left,bottom,right,top,w,h),dst_crs="EPSG:4326",resampling=Resampling.nearest)
        buf=io.BytesIO()
        Image.fromarray(dest).save(buf,format="PNG")
        uri="data:image/png;base64,"+base64.b64encode(buf.getvalue()).decode()
        texture_digest = hashlib.sha256(buf.getvalue()).hexdigest()
    ml,mb,mr,mt = transform_bounds(info["crs"], "EPSG:3857", *info["bounds"], densify_pts=21)
    vw,vh = viewport or (max(320,w),max(240,h))
    size = {"width":max(64,min(1920,int(vw))),"height":max(64,min(1200,int(vh)))}
    camera, projection, percent = camera_for_view(
        (left,bottom,right,top), (ml,mb,mr,mt), (size["width"],size["height"]),
        100+zoom_offset*10, mode, pitch, bearing, center, info["window"][2], fit)
    terrain_enabled = projection == "mercator"
    frame_id = next(_frame_ids)
    corners = [[left,top],[right,top],[right,bottom],[left,bottom]]
    texture = texture_digest, tuple(map(tuple,corners))
    if _session:
        try:
            page = _session["page"]
            if page.viewport_size != size:
                page.set_viewport_size(size)
            page.evaluate(_APPLY_CAMERA_JS, {"camera":camera,"projection":projection,"terrain":terrain_enabled,"exaggeration":exaggeration,"opacity":opacity,"changed":texture != _session["texture"],"uri":uri if texture != _session["texture"] else "", "corners":corners})
            _session.update(texture=texture, source_key=key, pixels=pixels, source_data=(uri,texture_digest))
            page.evaluate("() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))")
            _sync_vectors(page, vectors)
            _session.update(frame_id=frame_id, percent=percent)
            return _capture(page, percent=percent, frame_id=frame_id, settle=True)
        except Exception:
            _close()
    p = sync_playwright().start()
    try:
        browser = p.chromium.launch(args=["--enable-webgl","--ignore-gpu-blocklist"])
        page = browser.new_page(viewport=size)
        _session.update(playwright=p,browser=browser,page=page,texture=texture,source_key=key,pixels=pixels,
                        source_data=(uri,texture_digest),dem=dem,dem_path=dem_path,resolution=resolution)
        if dem is not None or dem_path is not None:
            tile_source = RasterTerrainTiles(dem_path, resolution) if dem_path else TerrainTiles(dem, info)
            def serve_dem(route):
                try:
                    z,x,y = map(int, urlsplit(route.request.url).path.strip("/").removesuffix(".png").split("/"))
                    route.fulfill(status=200, content_type="image/png", body=tile_source.png(z,x,y),
                                  headers={"Access-Control-Allow-Origin":"*"})
                except Exception:
                    route.fulfill(status=404, body="")
            page.route("https://tui-terrain.invalid/**", serve_dem)
            dem_source = {"type":"raster-dem","tiles":["https://tui-terrain.invalid/{z}/{x}/{y}.png"],
                          "encoding":"terrarium","tileSize":256,"maxzoom":tile_source.maxzoom,
                          "bounds":tile_source.bounds}
        else:
            dem_source = {"type":"raster-dem","tiles":["https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png"],
                          "encoding":"terrarium","tileSize":256,"maxzoom":PUBLIC_DEM_MAXZOOM.get(resolution,14)}

        if True:
            # Deterministic decorative starfield behind the transparent globe canvas.
            import random
            from PIL import ImageDraw, ImageFilter
            rng = random.Random(42)
            size = page.viewport_size
            sw, sh = size["width"], size["height"]
            sky = Image.new("RGB", (sw, sh), (5, 9, 20))
            glow = Image.new("RGB", (sw, sh))
            draw = ImageDraw.Draw(glow)
            for _ in range(2400):
                x = rng.randrange(sw)
                y = int(sh*.35 + .35*(x-sw/2) + rng.gauss(0, sh*.12))
                v = rng.randrange(8, 48)
                draw.point((x,y), fill=(v, int(v*.8), int(v*.9)))
            from PIL import ImageChops
            sky = ImageChops.add(sky, glow.filter(ImageFilter.GaussianBlur(5)))
            draw = ImageDraw.Draw(sky)
            for _ in range(max(300, sw*sh//500)):
                x,y = rng.randrange(sw),rng.randrange(sh)
                v = rng.randrange(45, 220)
                draw.point((x,y), fill=(v,v,min(255,v+15)))
                if v > 210:
                    draw.point((x+1,y), fill=(65,70,85))
            background = io.BytesIO()
            sky.save(background, format="PNG")
            sky_uri = base64.b64encode(background.getvalue()).decode()
            page.set_content('<style>body{margin:0;background:#050914 url(data:image/png;base64,'+sky_uri+') center/cover no-repeat}#map{width:100vw;height:100vh;background:transparent}canvas{background:transparent!important}</style><div id="map"></div>')
            page.add_script_tag(url="https://unpkg.com/maplibre-gl@5.16.0/dist/maplibre-gl.js")
            page.evaluate(_CREATE_MAP_JS,{"camera":camera,"projection":projection,"terrain":terrain_enabled,"uri":uri,"corners":corners,"opacity":opacity,"exaggeration":exaggeration,"demSource":dem_source})
            page.wait_for_function("window.map && map.isStyleLoaded()",timeout=45000)
            _sync_vectors(page, vectors)
            _session.update(frame_id=frame_id, percent=percent)
            return _capture(page, percent=percent, frame_id=frame_id)
    except Exception:
        if _session:
            _close()
        else:
            p.stop()
        raise


def pick_location(x, y):
    """Pick geographic coordinates from normalized displayed frame coordinates."""
    return _executor.submit(_pick_location, x, y).result()

def _pick_location(x, y):
    if not _session or not (0 <= x <= 1 and 0 <= y <= 1):
        return None
    return _session["page"].evaluate("""p => {
        const c = map.getCanvas();
        const point = [p[0]*c.clientWidth,p[1]*c.clientHeight];
        if (typeof map.isPointOnSurface === 'function' && !map.isPointOnSurface(point)) return null;
        const ll = map.unproject(point);
        return Number.isFinite(ll.lng) && Number.isFinite(ll.lat) && Math.abs(ll.lat)<=90 ? [ll.lng,ll.lat] : null;
    }""", [x,y])


def pan_location(dx, dy):
    """Pan relative to the camera actually displayed, including its pitch."""
    return _executor.submit(_pan_location, dx, dy).result()


def _pan_location(dx, dy):
    if not _session:
        return None
    page = _session["page"]
    point = _pick_location(.5-dx,.5-dy)
    if point is not None:
        return point
    state = page.evaluate("""() => ({
        center:map.getCenter().toArray(), zoom:map.getZoom(), bearing:map.getBearing()
    })""")
    size = page.viewport_size
    return pan_center(state["center"], state["zoom"], (size["width"],size["height"]), dx, dy, state["bearing"])


def refresh_capture(frame_id):
    """Refresh a pending frame without reloading tiles or moving the camera."""
    return _executor.submit(_refresh_capture, frame_id).result()


def _refresh_capture(frame_id):
    if not _session or _session.get("frame_id") != frame_id:
        return None
    return _capture(_session["page"], settle=False, percent=_session["percent"], frame_id=frame_id)


def _capture(page, settle=True, percent=100, frame_id=None):
    from playwright.sync_api import TimeoutError
    try:
        if settle:
            page.wait_for_function("map.areTilesLoaded() && !map.isMoving()", timeout=1800)
    except TimeoutError:
        pass
    image = Image.open(io.BytesIO(page.screenshot(type="jpeg", quality=85, timeout=10000))).convert("RGB")
    # MapLibre 5.16 reports the rendered camera target elevation, not a DEM
    # coverage survey. Avoid inventing a range from the full science raster.
    state = page.evaluate(_CAPTURE_STATE_JS)
    state["percent"] = percent
    state["frame_id"] = frame_id
    image.info["terrain_camera"] = state
    return image


def _sync_vectors(page, vectors):
    vectors = vectors or {}
    digest = hashlib.sha256(repr(vectors).encode()).hexdigest()
    if _session.get("vector_digest") == digest:
        return
    page.evaluate("""items => {
        for (const id of (window.vectorIds || [])) {
            for (const suffix of ['fill','line','point']) if(map.getLayer(id+suffix)) map.removeLayer(id+suffix);
            if(map.getSource(id)) map.removeSource(id);
        }
        window.vectorIds = [];
        Object.values(items).forEach((data,i) => {
            const id = 'vector-'+i;
            map.addSource(id,{type:'geojson',data});
            map.addLayer({id:id+'fill',source:id,type:'fill',filter:['==','$type','Polygon'],paint:{'fill-color':'#00d9ff','fill-opacity':0.28}});
            map.addLayer({id:id+'line',source:id,type:'line',filter:['in','$type','LineString','Polygon'],paint:{'line-color':'#00d9ff','line-width':2}});
            map.addLayer({id:id+'point',source:id,type:'circle',filter:['==','$type','Point'],paint:{'circle-color':'#ffce54','circle-radius':4,'circle-stroke-color':'#17202a','circle-stroke-width':1}});
            window.vectorIds.push(id);
        });
    }""", vectors)
    _session["vector_digest"] = digest
