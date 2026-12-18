"""Offline regression tests for shared 3D camera, tile recovery, and navigation."""
import io
import tempfile
import unittest
from pathlib import Path
from urllib.error import HTTPError

import numpy as np
from PIL import Image

from tui_platform.aws.terrain_camera import stac_terrain_camera
from tui_platform.aws.public_terrain import PublicTileCache, parent_tile
from tui_platform.stac.nav_graphic import compose


def encoded(values):
    packed = np.floor((np.asarray(values, dtype="float64") + 32768) * 256).astype("uint32")
    data = np.stack(((packed >> 16) & 255, (packed >> 8) & 255, packed & 255), axis=-1).astype("uint8")
    buf = io.BytesIO()
    Image.fromarray(data).save(buf, format="PNG")
    return buf.getvalue()


def decoded(data):
    rgb = np.asarray(Image.open(io.BytesIO(data)), dtype="float64")
    return rgb[..., 0]*256 + rgb[..., 1] + rgb[..., 2]/256 - 32768


class SharedTerrainTests(unittest.TestCase):
    def test_percent_moves_from_globe_to_local_detail(self):
        points = [(12, 41), (13, 42)]
        low, projection, _ = stac_terrain_camera(points, (1200, 900), 1, 55, 0, (12.5, 41.5))
        self.assertEqual(projection, "globe")
        self.assertEqual(low["pitch"], 0)
        high, projection, percent = stac_terrain_camera(points, (1200, 900), 100, 55, 0, (12.5, 41.5))
        self.assertEqual(projection, "mercator")
        self.assertGreaterEqual(high["zoom"], 14)
        self.assertEqual(high["pitch"], 55)
        self.assertEqual(percent, 100)

    def test_fit_dateline_uses_short_extent(self):
        camera, projection, percent = stac_terrain_camera(
            [(179.5, 10), (-179.5, 11)], (1200, 900), 100, 55, 0, (0, 0), True)
        self.assertGreater(camera["zoom"], 7)
        self.assertAlmostEqual(abs(camera["center"][0]), 180)
        self.assertEqual(projection, "mercator")
        self.assertLess(percent, 100)

    def test_parent_crop_preserves_measured_elevation_and_gradient(self):
        parent = encoded(np.tile(np.arange(256)*2 + 500, (256, 1)))
        left = decoded(parent_tile(parent, 5, 8, 10, 4))
        right = decoded(parent_tile(parent, 5, 9, 10, 4))
        self.assertGreater(left.min(), 499)
        self.assertGreater(right.mean(), left.mean())
        self.assertGreater(np.ptp(right), 200)

    def test_missing_tile_falls_back_and_caches_native_parent(self):
        parent = encoded(np.full((256,256), 1350))
        calls = []
        def fetch(z, x, y):
            calls.append((z,x,y))
            if z == 5:
                raise HTTPError("https://example.invalid", 404, "missing", {}, None)
            return parent
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as temp:
            cache = PublicTileCache(temp, fetch)
            data, fallback = cache.get(5, 8, 10)
            self.assertTrue(fallback)
            self.assertTrue(np.allclose(decoded(data),1350))
            self.assertEqual(calls, [(5,8,10),(4,4,5)])
            self.assertEqual(cache.get(5,8,10), (data, True))
            self.assertEqual(len(calls), 2)
            self.assertFalse((Path(temp)/"5/8/10.png").exists())
            second = PublicTileCache(temp, lambda *_: self.fail("cached parent should be read locally"))
            self.assertEqual(second.get(4,4,5), (parent, False))

    def test_missing_all_ancestors_fails_not_flat_zero(self):
        def fetch(*_):
            raise HTTPError("https://example.invalid",404,"missing",{},None)
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as temp:
            with self.assertRaises(OSError):
                PublicTileCache(temp,fetch).get(5,8,10)

    def test_navigation_art_does_not_mutate_raw_map_or_camera(self):
        image = Image.new("RGB",(1200,900),"#253b49")
        image.info["terrain_camera"] = {"percent": 42}
        before = image.tobytes()
        painted = compose(image,42)
        self.assertEqual(image.tobytes(),before)
        self.assertEqual(painted.size,image.size)
        self.assertEqual(painted.info,image.info)
        self.assertNotEqual(painted.tobytes(),before)
        self.assertEqual(painted.getpixel((1000,800)),image.getpixel((1000,800)))


if __name__ == "__main__":
    unittest.main()
