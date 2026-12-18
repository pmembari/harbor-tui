"""Regression tests for the AWS GeoKit camera and native DEM source."""
import io
import math
import unittest

import numpy as np
from PIL import Image

from tui_platform.aws.terrain_camera import (
    PUBLIC_DEM_MAXZOOM, camera_for_view, pan_center, zoom_offset,
)

CONTINENT = (-84,-56,-34,13)
PROJECTED = (-9350000,-7550000,-3780000,1460000)
VIEWPORT = (1440,668)


class TerrainCameraTests(unittest.TestCase):
    def camera(self, percent, **kwargs):
        return camera_for_view(CONTINENT, PROJECTED, VIEWPORT, percent, **kwargs)

    def test_100_percent_is_local_not_continent_fit(self):
        close, projection, value = self.camera(100)
        fitted, fit_projection, fit_value = self.camera(100, fit=True)
        self.assertEqual(value,100)
        self.assertEqual(projection,"mercator")
        self.assertGreaterEqual(close["zoom"],14)
        self.assertGreater(close["pitch"],0)
        self.assertLess(fitted["zoom"],5)
        self.assertEqual(fit_projection,"globe")
        self.assertLess(fit_value,100)
        self.assertAlmostEqual(self.camera(fit_value)[0]["zoom"],fitted["zoom"])

    def test_whole_globe_is_centered_and_nadir(self):
        camera, projection, value = self.camera(1, pitch=75)
        self.assertEqual(projection,"globe")
        self.assertEqual(camera["pitch"],0)
        diameter = 512*2**camera["zoom"]/math.pi
        self.assertLessEqual(diameter,.71*min(VIEWPORT))
        self.assertEqual(value,1)
        self.assertEqual(camera["center"],[-59.,-21.5])

    def test_zoom_increases_continuously_with_percentage(self):
        cameras = [self.camera(n)[0] for n in range(1,101)]
        self.assertTrue(all(a["zoom"] < b["zoom"] for a,b in zip(cameras,cameras[1:])))
        self.assertTrue(all(a["pitch"] <= b["pitch"] for a,b in zip(cameras,cameras[1:])))
        self.assertAlmostEqual(100+10*zoom_offset(1),1)

    def test_clicked_focus_retained_at_detail_zoom(self):
        camera, projection, _ = self.camera(100,center=(-72.5,-13.1),pitch=70)
        np.testing.assert_allclose(camera["center"],[-72.5,-13.1])
        self.assertEqual(camera["pitch"],70)
        self.assertEqual(projection,"mercator")

    def test_local_fit_and_native_raster_scale(self):
        bounds = (-73.01,-13.01,-73,-13)
        projected = (0,0,1100,1100)
        camera, projection, value = camera_for_view(bounds,projected,VIEWPORT,100,fit=True)
        self.assertEqual(projection,"mercator")
        self.assertGreater(camera["zoom"],14)
        self.assertTrue(1 <= value <= 100)
        raster, _, _ = camera_for_view(bounds,projected,VIEWPORT,100,mode="raster",native_width=10000)
        self.assertGreaterEqual(raster["zoom"],camera["zoom"])

    def test_panning_scales_with_actual_zoom(self):
        center = [-72.5,-13.1]
        wide = pan_center(center,2,VIEWPORT,.1,0)
        close = pan_center(center,14,VIEWPORT,.1,0)
        self.assertGreater(abs(wide[0]-center[0]),1000*abs(close[0]-center[0]))
        self.assertLess(close[0],center[0])

    def test_resolution_caps_distinguish_public_dem_quality(self):
        self.assertLess(PUBLIC_DEM_MAXZOOM["Coarse"],PUBLIC_DEM_MAXZOOM["Adaptive"])
        self.assertLess(PUBLIC_DEM_MAXZOOM["Adaptive"],PUBLIC_DEM_MAXZOOM["Detailed"])

    def test_frame_capture_preserves_actual_camera_status(self):
        try:
            from playwright.sync_api import TimeoutError
        except ImportError:
            self.skipTest("playwright unavailable")
        from tui_platform.aws.maplibre_view import _capture

        class Page:
            def wait_for_function(self, script, timeout):
                raise TimeoutError("tiles still loading")
            def screenshot(self, **kwargs):
                buf = io.BytesIO()
                Image.new("RGB",(64,64)).save(buf,format="JPEG")
                return buf.getvalue()
            def evaluate(self, script):
                return {"zoom":14, "pitch":60, "projection":"mercator",
                        "center":[-72,-13], "terrain":True, "ready":False,
                        "settled":False, "dem_error":False, "elevation":None}

        frame = _capture(Page(),percent=100,frame_id=2)
        state = frame.info["terrain_camera"]
        self.assertEqual(frame.size,(64,64))
        self.assertEqual(state["percent"],100)
        self.assertEqual(state["frame_id"],2)
        self.assertFalse(state["ready"])
        self.assertIsNone(state["elevation"])

    def test_native_dem_window_preserves_relief(self):
        try:
            import rasterio
        except ImportError:
            self.skipTest("rasterio unavailable")
        from rasterio.transform import from_bounds
        from tui_platform.aws.terrain import RasterTerrainTiles
        from tempfile import TemporaryDirectory
        from pathlib import Path
        z,x,y = 12, 1250, 2200
        world = RasterTerrainTiles.WORLD
        step = 2*world/2**z
        l,t = -world+x*step,world-y*step
        dem = np.repeat(np.linspace(-100,3000,256,dtype="float32")[:,None],256,axis=1)
        with TemporaryDirectory() as temp:
            path = str(Path(temp)/"dem.tif")
            with rasterio.open(path,"w",driver="GTiff",height=256,width=256,count=1,
                               dtype="float32",crs="EPSG:3857",
                               transform=from_bounds(l,t-step,l+step,t,256,256)) as dst:
                dst.write(dem,1)
            source = RasterTerrainTiles(path)
            self.assertGreaterEqual(source.maxzoom,z)
            png = source.png(z,x,y)
            rgb = np.asarray(Image.open(io.BytesIO(png)),dtype=float)
            decoded = rgb[...,0]*256+rgb[...,1]+rgb[...,2]/256-32768
            np.testing.assert_allclose(decoded,dem,atol=.02)
            self.assertIs(source.png(z,x,y),png)


class MapLibreProjectionTests(unittest.TestCase):
    def run_browser_script(self, body):
        """Execute the actual injected JavaScript, not a Python imitation."""
        import shutil
        import subprocess
        node = shutil.which("node")
        if not node:
            self.skipTest("Node unavailable for JavaScript regression tests")
        from tui_platform.aws.maplibre_view import (
            _APPLY_CAMERA_JS, _CREATE_MAP_JS, _CAPTURE_STATE_JS,
        )
        setup = """
const assert = require("node:assert/strict");
global.window = global;
class MapStub {
    constructor(options) {
        this.projection = options.style.projection;
        this.internalProjection = this.projection?.type ?? "mercator";
        this.terrain = null;
        this.events = {};
        this.calls = [];
    }
    getProjection() { return this.projection; }
    // Reproduce MapLibre 5.16 style.ts: the same-projection early
    // return can leave the public projection specification undefined.
    setProjection(value) {
        if (this.internalProjection === value.type) return;
        this.calls.push("projection:" + value.type);
        this.projection = value;
        this.internalProjection = value.type;
    }
    getTerrain() { return this.terrain; }
    setTerrain(value) {
        if (value) assert.equal(this.internalProjection, "mercator");
        this.calls.push(value ? "terrain:on" : "terrain:off");
        this.terrain = value;
    }
    on(event, handler) { this.events[event] = handler; }
    setSky() {}
    jumpTo(camera) { this.camera = camera; }
    setPaintProperty() {}
    setLayoutProperty() {}
    getZoom() { return this.camera.zoom; }
    getPitch() { return this.camera.pitch; }
    getCenter() { return {toArray: () => this.camera.center}; }
    isSourceLoaded() { return true; }
    getCameraTargetElevation() { return 2400; }
    areTilesLoaded() { return true; }
    isMoving() { return false; }
}
global.maplibregl = {Map: MapStub};
const local = {projection:"mercator",terrain:true,exaggeration:2,
    camera:{center:[-72,-13],zoom:10,pitch:60,bearing:0},opacity:0.65};
const globe = {...local,projection:"globe",terrain:false,
    camera:{...local.camera,zoom:2,pitch:0}};
"""
        script = (setup + "\nconst applyCamera = (" + _APPLY_CAMERA_JS
                  + ");\nconst createMap = (" + _CREATE_MAP_JS
                  + ");\nconst captureState = (" + _CAPTURE_STATE_JS + ");\n" + body)
        result = subprocess.run([node, "-"], input=script, text=True,
                                capture_output=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_default_mercator_missing_projection_camera_and_capture(self):
        self.run_browser_script("""
global.map = new MapStub({style:{}});
assert.equal(map.getProjection(), undefined);
applyCamera(local);
assert.equal(map.getProjection(), undefined);
const state = captureState();
assert.equal(state.projection, "mercator");
assert.equal(state.terrain, true);
assert.equal(state.ready, true);
assert.equal(state.elevation, 1200);
assert.equal(state.zoom, 10);
map.projection = null;
assert.equal(captureState().projection, "mercator");
applyCamera({...local,camera:{...local.camera,zoom:14}});
assert.equal(captureState().zoom,14);
""")

    def test_initial_map_and_round_trip_between_projections(self):
        self.run_browser_script("""
createMap(local);
assert.deepEqual(map.getProjection(), {type:"mercator"});
map.events["style.load"]();
assert.equal(captureState().terrain, true);
map.calls = [];
applyCamera(globe);
assert.deepEqual(map.calls, ["terrain:off","projection:globe"]);
assert.equal(captureState().projection, "globe");
assert.equal(captureState().terrain, false);
map.calls = [];
applyCamera(local);
assert.deepEqual(map.calls, ["projection:mercator","terrain:on"]);
assert.equal(captureState().projection, "mercator");
assert.equal(captureState().terrain, true);
applyCamera({...local,exaggeration:4});
assert.equal(captureState().elevation, 600);
createMap(globe);
map.events["style.load"]();
assert.equal(captureState().projection, "globe");
assert.equal(captureState().terrain, false);
""")


if __name__ == "__main__":
    unittest.main()
