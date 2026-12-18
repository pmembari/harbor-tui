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
from .terrain_runtime import RenderFrameCache
from .public_terrain import terrain_origin, public_source
from ..shared.map_frame import PREVIEW_RATIO, presentation_image

_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="maplibre")
_session = {}
_frame_ids = count(1)

# MapLibre 5.16 can return no projection specification for its default
# Mercator projection, even immediately after setProjection({type:"mercator"}).
# Explicitly initialise the style and interpret missing metadata as Mercator.
_APPLY_CAMERA_JS = """a => {
                window.demError = false;
                if (typeof map.setPixelRatio === 'function' && window.mapPixelRatio !== a.pixelRatio) {
                    map.setPixelRatio(a.pixelRatio); window.mapPixelRatio = a.pixelRatio;
                }
                const terrain = map.getTerrain();
                if (!a.terrain && terrain) map.setTerrain(null);
                if ((map.getProjection()?.type ?? "mercator") !== a.projection) map.setProjection({type:a.projection});
                if (a.terrain && (!terrain || terrain.exaggeration !== a.exaggeration)) {
                    map.setTerrain({source:'dem',exaggeration:a.exaggeration});
                }
                map.jumpTo(a.camera);
                if (window.geokitOpacity !== a.opacity) {
                    map.setPaintProperty('science','raster-opacity',a.opacity);
                    window.geokitOpacity = a.opacity;
                }
                if(a.changed) map.getSource('science').updateImage({url:a.uri,coordinates:a.corners});
            }"""

_CREATE_MAP_JS = """a => {
              window.geokitStyleReady = false;
              window.geokitOpacity = a.opacity;
              window.geokitRenderSerial = 0;
              window.mapPixelRatio = a.pixelRatio;
              window.map = new maplibregl.Map({container:'map',pixelRatio:a.pixelRatio,minZoom:-2,maxPitch:75,maxTileCacheSize:128,maxTileCacheZoomLevels:5,fadeDuration:0,center:a.camera.center,zoom:a.camera.zoom,pitch:a.camera.pitch,bearing:a.camera.bearing,canvasContextAttributes:{preserveDrawingBuffer:true},style:{version:8,projection:{type:a.projection},sources:{
                satellite:{type:'raster',tiles:['https://tiles.maps.eox.at/wmts/1.0.0/s2cloudless-2020_3857/default/g/{z}/{y}/{x}.jpg'],tileSize:256,maxzoom:14,attribution:'Sentinel-2 cloudless 2020 by EOX'},
                dem:a.demSource,
                relief:a.demSource,
                science:{type:'image',url:a.uri,coordinates:a.corners}},layers:[{id:'satellite',type:'raster',source:'satellite',paint:{'raster-fade-duration':0}},{id:'science',type:'raster',source:'science',paint:{'raster-opacity':a.opacity,'raster-resampling':'nearest','raster-fade-duration':0}},{id:'terrain-relief',type:'hillshade',source:'relief',minzoom:5,layout:{visibility:'visible'},paint:{'hillshade-exaggeration':0.65,'hillshade-shadow-color':'#252525','hillshade-highlight-color':'#ffffff','hillshade-accent-color':'#555555','hillshade-illumination-direction':315,'hillshade-illumination-anchor':'map'}}]}});
              window.demError = false;
              map.on('render',()=>{window.geokitRenderSerial++;});
              map.on('error', e => {
                if (e.sourceId === 'dem' || e.sourceId === 'relief' ||
                    /elevation-tiles-prod|tui-terrain[.]invalid|terrarium/.test(String(e.error || ''))) window.demError = true;
              });
              map.on('style.load',()=>{map.setProjection({type:a.projection});map.setSky({'sky-color':'rgba(0,0,0,0)','horizon-color':'rgba(0,0,0,0)','fog-color':'rgba(0,0,0,0)','atmosphere-blend':0});if(a.terrain) map.setTerrain({source:'dem',exaggeration:a.exaggeration});map.jumpTo(a.camera);window.geokitStyleReady = true;});
            }"""

_CAPTURE_STATE_JS = """() => {
        const terrain = map.getTerrain();
        const reliefReady = !map.getSource('relief') || map.isSourceLoaded('relief');
        const ready = !!terrain && map.isSourceLoaded('dem') && reliefReady && !window.demError;
        const elevation = ready ? map.getCameraTargetElevation()/terrain.exaggeration : null;
        let pan_basis = null, viewport = null;
        if (typeof map.getCanvas === "function" && typeof map.unproject === "function") {
            const c = map.getCanvas(), w = c.clientWidth, h = c.clientHeight;
            viewport = [w,h];
            try {
                const points = [[w*.5,h*.5],[w*.4,h*.5],[w*.5,h*.4]];
                if (w && h && points.every(p => typeof map.isPointOnSurface !== "function" || map.isPointOnSurface(p))) {
                    const [o,x,y] = points.map(p => map.unproject(p));
                    const d = e => [((e.lng-o.lng+540)%360-180)*10,(e.lat-o.lat)*10];
                    const basis = [d(x),d(y)];
                    if (basis.flat().every(Number.isFinite)) pan_basis = basis;
                }
            } catch (_) {}
        }
        return {zoom:map.getZoom(), pitch:map.getPitch(), center:map.getCenter().toArray(),
            pixel_ratio:window.mapPixelRatio ?? 1,
            bearing:typeof map.getBearing === "function" ? map.getBearing() : 0, viewport, pan_basis,
            projection:(map.getProjection()?.type ?? "mercator"), terrain:!!terrain, ready,
            render_serial:window.geokitRenderSerial ?? 0,
            settled:map.areTilesLoaded() && !map.isMoving() && (!terrain || ready), dem_error:!!window.demError, elevation:Number.isFinite(elevation) ? elevation : null};
    }"""

_NEXT_PAINT_JS = """() => new Promise(resolve => {
    let timer;
    function done() { clearTimeout(timer); map.off('render',done); resolve(); }
    map.on('render',done);
    timer = setTimeout(done,150);
    map.triggerRepaint();
})"""

_CANVAS_JPEG_JS = """() => {
    const source = map.getCanvas();
    const target = window.captureCanvas || (window.captureCanvas = document.createElement('canvas'));
    if(target.width !== source.width || target.height !== source.height) {
        target.width=source.width; target.height=source.height;
    }
    const ctx = target.getContext('2d',{alpha:false});
    ctx.fillStyle='#050914';ctx.fillRect(0,0,target.width,target.height);
    ctx.drawImage(source,0,0);
    return target.toDataURL('image/jpeg',0.82).split(',')[1];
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


def installed_chromium():
    import shutil
    return tuple(dict.fromkeys(path for name in (
        "chromium", "chromium-browser", "google-chrome-stable", "google-chrome", "google-chrome-beta"
    ) if (path := shutil.which(name))))


def launch_map_browser(driver):
    options = dict(headless=True, args=["--enable-webgl", "--ignore-gpu-blocklist"])
    try:
        return driver.chromium.launch(**options)
    except Exception as bundled_error:
        for path in installed_chromium():
            try:
                return driver.chromium.launch(executable_path=path, **options)
            except Exception:
                continue
        raise bundled_error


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
        if not present and not installed_chromium():
            install("playwright", "install", "chromium")

def render(info, pixels, colors, mode="earth", pitch=70, bearing=0, opacity=.65, zoom_offset=0, center=None, viewport=None, vectors=None, exaggeration=2, dem=None, *, dem_path=None, resolution="Adaptive", fit=False, preview=False):
    return _executor.submit(_render, info, pixels, colors, mode, pitch, bearing, opacity, zoom_offset, center, viewport, vectors, exaggeration, dem, dem_path, resolution, fit, preview).result()

def _render(info, pixels, colors, mode, pitch, bearing, opacity, zoom_offset, center, viewport, vectors, exaggeration, dem, dem_path=None, resolution="Adaptive", fit=False, preview=False):
    pixel_ratio = PREVIEW_RATIO if preview else 1.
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
    h,w = pixels.shape
    key = (repr(info["crs"]), repr(info["transform"]), repr(info["window"]),
           tuple(info["bounds"]), pixels.shape, colors.size)
    same_scene = (_session.get("source_key") == key and _session.get("pixels") is pixels
                  and _session.get("colors") is colors)
    if same_scene:
        uri, texture_digest = _session["source_data"]
        left,bottom,right,top = _session["geo_bounds"]
        ml,mb,mr,mt = _session["mercator_bounds"]
    else:
        left,bottom,right,top = transform_bounds(info["crs"], "EPSG:4326", *info["bounds"])
        ml,mb,mr,mt = transform_bounds(info["crs"], "EPSG:3857", *info["bounds"], densify_pts=21)
        # Reproject only when the scene/palette changes, never during navigation.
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
    scene = dict(source_key=key,pixels=pixels,colors=colors,source_data=(uri,texture_digest),
                 geo_bounds=(left,bottom,right,top),mercator_bounds=(ml,mb,mr,mt))
    vw,vh = viewport or (max(320,w),max(240,h))
    size = {"width":max(64,min(1920,int(vw))),"height":max(64,min(1200,int(vh)))}
    camera, projection, percent = camera_for_view(
        (left,bottom,right,top), (ml,mb,mr,mt), (size["width"],size["height"]),
        100+zoom_offset*10, mode, pitch, bearing, center, info["window"][2], fit)
    terrain_enabled = projection == "mercator"
    frame_id = next(_frame_ids)
    corners = [[left,top],[right,top],[right,bottom],[left,bottom]]
    texture = texture_digest, tuple(map(tuple,corners))
    vector_digest = hashlib.sha256(repr(vectors or {}).encode()).hexdigest()
    frame_key = (texture, tuple(size.values()), tuple(camera["center"]), camera["zoom"],
                 camera["pitch"], camera["bearing"], projection, exaggeration, opacity, vector_digest, pixel_ratio)
    if _session:
        try:
            page = _session["page"]
            cached = _session["frames"].get(frame_key)
            if cached is not None and _session.get("frame_key") == frame_key:
                _session.update(frame_id=frame_id,percent=percent)
                jpeg, state = cached
                return _frame_image(jpeg,state,percent,frame_id)
            if page.viewport_size != size:
                page.set_viewport_size(size)
            page.evaluate(_APPLY_CAMERA_JS, {"camera":camera,"projection":projection,"terrain":terrain_enabled,"pixelRatio":pixel_ratio,"exaggeration":exaggeration,"opacity":opacity,"changed":texture != _session["texture"],"uri":uri if texture != _session["texture"] else "", "corners":corners})
            if texture != _session["texture"]:
                _session["frames"].clear()
            _session.update(texture=texture, **scene)
            _sync_vectors(page, vectors, vector_digest)
            _session.update(frame_id=frame_id, percent=percent, frame_key=frame_key, projection=projection)
            if cached is not None:
                jpeg, state = cached
                return _frame_image(jpeg, state, percent, frame_id)
            page.evaluate(_NEXT_PAINT_JS)
            return _capture(page, percent=percent, frame_id=frame_id, settle=False,
                            fast=projection == "mercator")
        except Exception:
            _close()
    p = sync_playwright().start()
    try:
        browser = launch_map_browser(p)
        page = browser.new_page(viewport=size)
        origin = terrain_origin()
        _session.update(playwright=p,browser=browser,page=page,texture=texture,
                        dem=dem,dem_path=dem_path,resolution=resolution,frames=RenderFrameCache(),**scene)
        page.goto(origin + "/")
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
            dem_source = public_source(origin, PUBLIC_DEM_MAXZOOM.get(resolution,14))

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
            page.evaluate(_CREATE_MAP_JS,{"camera":camera,"projection":projection,"terrain":terrain_enabled,"uri":uri,"corners":corners,"opacity":opacity,"exaggeration":exaggeration,"demSource":dem_source,"pixelRatio":pixel_ratio})
            page.wait_for_function("window.geokitStyleReady === true",timeout=45000)
            _sync_vectors(page, vectors, vector_digest)
            _session.update(frame_id=frame_id, percent=percent, frame_key=frame_key, projection=projection)
            page.evaluate(_NEXT_PAINT_JS)
            return _capture(page, percent=percent, frame_id=frame_id, settle=False,
                            fast=projection == "mercator")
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
    return _capture(_session["page"], settle=False, percent=_session["percent"], frame_id=frame_id,
                    fast=_session.get("projection") == "mercator")


def _frame_image(jpeg, state, percent, frame_id):
    image = Image.open(io.BytesIO(jpeg)).convert("RGB")
    state = dict(state, percent=percent, frame_id=frame_id)
    image.info["terrain_camera"] = state
    image.info["terrain_frame_digest"] = hashlib.blake2b(jpeg,digest_size=12).digest()
    preview = state.get("pixel_ratio",1) < 1
    viewport = state.get("viewport") or image.size
    return presentation_image(image, viewport, preview)


def _capture(page, settle=True, percent=100, frame_id=None, fast=False):
    from playwright.sync_api import TimeoutError
    try:
        if settle:
            page.wait_for_function("map.areTilesLoaded() && !map.isMoving()", timeout=1800)
    except TimeoutError:
        pass
    # In local terrain mode, copy the existing WebGL canvas instead of a
    # full Chromium page screenshot (which waits on compositor machinery).
    # Globe mode retains its decorative background; screenshot is a fallback.
    state = page.evaluate(_CAPTURE_STATE_JS)
    previous = _session.get("last_capture")
    if (_session.get("page") is page and previous is not None and previous[0] == frame_id
            and previous[1] == state):
        return previous[2]
    jpeg = None
    if fast:
        try:
            jpeg = base64.b64decode(page.evaluate(_CANVAS_JPEG_JS), validate=True)
        except Exception:
            pass
    if jpeg is None:
        jpeg = page.screenshot(type="jpeg", quality=82, timeout=10000)
    viewport = page.viewport_size if hasattr(page,"viewport_size") else None
    if not state.get("viewport") and viewport:
        state["viewport"] = [viewport["width"],viewport["height"]]
    image = _frame_image(jpeg, state, percent, frame_id)
    if _session.get("page") is page and _session.get("frame_id") == frame_id:
        if state.get("pixel_ratio",1) >= 1:
            _session["frames"].put(_session["frame_key"], jpeg, state)
        _session["last_capture"] = (frame_id,dict(state),image)
    return image


def _sync_vectors(page, vectors, digest=None):
    vectors = vectors or {}
    digest = digest or hashlib.sha256(repr(vectors).encode()).hexdigest()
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
