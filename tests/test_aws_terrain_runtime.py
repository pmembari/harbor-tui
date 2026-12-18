"""Offline regression and synthetic performance tests for responsive GeoKit."""
import asyncio
import base64
import io
import unittest
from unittest.mock import patch

from PIL import Image

from tui_platform.aws.terrain_camera import pan_from_frame
from tui_platform.aws.terrain_runtime import LatestRenderQueue, RenderFrameCache


class QueueTests(unittest.IsolatedAsyncioTestCase):
    async def test_rapid_navigation_coalesces_to_latest_and_yields_ui(self):
        queue = LatestRenderQueue()
        started = asyncio.Event()
        release = asyncio.Event()
        rendered = []
        ui_ticks = 0
        async def render(index):
            rendered.append(index)
            if index == 0:
                started.set()
                await release.wait()
            # Simulated asynchronous renderer; the main loop remains available.
            await asyncio.sleep(.002)
        self.assertTrue(queue.offer((0,)))
        pump = asyncio.create_task(queue.drain(render))
        await started.wait()
        for index in range(1,501):
            self.assertFalse(queue.offer((index,)))
            await asyncio.sleep(0)
            ui_ticks += 1
        self.assertEqual(rendered,[0])
        release.set()
        await pump
        self.assertEqual(rendered,[0,500])
        self.assertEqual(ui_ticks,500)
        self.assertFalse(queue.running)
        self.assertIsNone(queue.pending)

    async def test_hiding_map_drops_queued_render(self):
        queue = LatestRenderQueue()
        release = asyncio.Event()
        started = asyncio.Event()
        rendered = []
        async def render(index):
            rendered.append(index)
            started.set()
            await release.wait()
        queue.offer((1,))
        pump = asyncio.create_task(queue.drain(render))
        await started.wait()
        queue.offer((2,))
        queue.clear()
        release.set()
        await pump
        self.assertEqual(rendered,[1])
        self.assertFalse(queue.running)
        self.assertTrue(queue.offer((3,)))
        await queue.drain(render)
        self.assertEqual(rendered,[1,3])


class FrameCacheTests(unittest.TestCase):
    def setUp(self):
        self.ready = {"settled":True,"terrain":True,"ready":True,"dem_error":False}

    def test_partial_or_failed_frames_are_not_cached(self):
        cache = RenderFrameCache()
        for flags in ({"settled":False},{"ready":False},{"dem_error":True}):
            cache.put("x", b"frame", {**self.ready,**flags})
            self.assertIsNone(cache.get("x"))
        cache.put("x",b"frame",self.ready)
        self.assertEqual(cache.get("x")[0], b"frame")

    def test_cache_bounds_and_lru(self):
        cache = RenderFrameCache(max_frames=2,max_bytes=10)
        cache.put("a",b"aaaa",self.ready)
        cache.put("b",b"bbbb",self.ready)
        cache.get("a")
        cache.put("c",b"cccc",self.ready)
        self.assertIsNone(cache.get("b"))
        self.assertEqual(cache.bytes,8)
        self.assertEqual(len(cache.frames),2)
        cache.put("oversize",b"x"*11,self.ready)
        self.assertIsNone(cache.get("oversize"))
        cache.clear()
        self.assertEqual(cache.bytes,0)

    def test_expired_frame_not_reused(self):
        cache = RenderFrameCache(ttl=1)
        with patch("tui_platform.aws.terrain_runtime.monotonic",return_value=10):
            cache.put("a",b"aaa",self.ready)
        with patch("tui_platform.aws.terrain_runtime.monotonic",return_value=12):
            self.assertIsNone(cache.get("a"))
        self.assertEqual(cache.bytes,0)

    def test_drag_uses_camera_basis_without_browser_call(self):
        state = {"center":[-72,-13],"zoom":14,"bearing":30,
                 "viewport":[1440,720],"pan_basis":[[-.12,.03],[.04,.18]]}
        # Successive drag events accumulate against requested camera, even
        # while the older camera is rendering on another thread.
        center = pan_from_frame(state["center"],state,.1,0)
        center = pan_from_frame(center,state,.1,.1)
        self.assertAlmostEqual(center[0],-72.02)
        self.assertAlmostEqual(center[1],-12.976)


class FastCaptureTests(unittest.TestCase):
    def test_hot_path_uses_existing_canvas_without_tile_wait_or_page_screenshot(self):
        try:
            from playwright.sync_api import TimeoutError
        except ImportError:
            self.skipTest("playwright unavailable")
        from tui_platform.aws.maplibre_view import _capture, _CANVAS_JPEG_JS, _CAPTURE_STATE_JS
        buf = io.BytesIO()
        Image.new("RGB",(96,64),"#233849").save(buf,format="JPEG")
        encoded = base64.b64encode(buf.getvalue()).decode()
        class Page:
            viewport_size = {"width":96,"height":64}
            def wait_for_function(self,*args,**kw):
                raise AssertionError("Navigation must not wait on tiles")
            def screenshot(self,*args,**kw):
                raise AssertionError("Local hot path must not use full screenshot")
            def evaluate(self,script):
                if script == _CANVAS_JPEG_JS:
                    return encoded
                if script == _CAPTURE_STATE_JS:
                    return {"zoom":12,"pitch":60,"center":[-72,-13],
                            "projection":"mercator","terrain":True,"settled":False,
                            "ready":False,"dem_error":False,"elevation":None}
                raise AssertionError(script)
        image = _capture(Page(),settle=False,fast=True,frame_id=123)
        self.assertEqual(image.size,(96,64))
        self.assertFalse(image.info["terrain_camera"]["settled"])
        self.assertEqual(image.info["terrain_camera"]["frame_id"],123)
        self.assertTrue(image.info["terrain_frame_digest"])


if __name__ == "__main__":
    unittest.main()
