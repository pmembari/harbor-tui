"""Offline regression tests for cell-aligned incremental map presentation."""
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from tui_platform.desktop.vscode_rfb import KittyTiles
from tui_platform.shared.map_frame import plan_tiles, presentation_image
from tui_platform.stac.nav_graphic import compose


class IncrementalMapTests(unittest.TestCase):
    geometry = (2, 4, 203, 53, 9, 18)
    size = (1827, 954)

    def test_idle_frame_and_single_changed_tile(self):
        image = Image.new("RGB", self.size, "blue")
        tiles, previous = plan_tiles(image, self.geometry, {})
        self.assertEqual(len(tiles), 45)
        self.assertEqual(sum(len(t.pixels) for t in tiles), 1827*954*4)
        self.assertEqual(plan_tiles(image, self.geometry, previous)[0], [])
        image.putpixel((400, 400), (0, 0, 0))
        changed, _ = plan_tiles(image, self.geometry, previous)
        self.assertEqual([t.key for t in changed], [(1, 1)])

    def test_preview_promotion_retains_geometry(self):
        image = Image.new("RGB", self.size, "green")
        preview = presentation_image(image.resize((1096,572)), self.size, True)
        low, digests = plan_tiles(preview, self.geometry, {})
        high, _ = plan_tiles(presentation_image(image, self.size, False), self.geometry, digests)
        self.assertEqual(preview.size, self.size)
        self.assertEqual(len(high), len(low))
        self.assertEqual([(t.key,t.cols,t.rows) for t in low], [(t.key,t.cols,t.rows) for t in high])
        self.assertLess(sum(len(t.pixels) for t in low), .4*sum(len(t.pixels) for t in high))

    def test_partial_edge_tile_has_exact_cell_extent(self):
        tiles, _ = plan_tiles(Image.new("RGB", self.size), self.geometry, {})
        self.assertEqual((tiles[-1].cols, tiles[-1].rows), (11,5))
        self.assertEqual(sum(t.cols*t.rows for t in tiles), 203*53)

    def test_controls_preserve_camera_and_quality_metadata(self):
        image = Image.new("RGB", (600,450))
        image.info["terrain_camera"] = {"center":[12,41],"percent":52}
        frame = presentation_image(image, (1000,750), True)
        decorated = compose(frame,52)
        self.assertEqual(decorated.info, frame.info)
        self.assertEqual(decorated.size, (1000,750))
        self.assertTrue(decorated.info["map_preview"])

    def test_stable_kitty_ids_on_changed_region(self):
        image = Image.new("RGB", self.size, "blue")
        tiles, digests = plan_tiles(image, self.geometry, {})
        commands = []
        with tempfile.TemporaryDirectory() as directory:
            transport = KittyTiles(commands.append, directory)
            transport.geometry = self.geometry
            for tile in tiles:
                transport.upload(tile.key,tile.pixels,tile.width,tile.height,tile.cols,tile.rows)
            ids = dict(transport.ids)
            for path in list(transport.pending):
                path.unlink()
            transport.reap()
            image.putpixel((400,400), (0,0,0))
            changed,_ = plan_tiles(image,self.geometry,digests)
            for tile in changed:
                transport.upload(tile.key,tile.pixels,tile.width,tile.height,tile.cols,tile.rows)
            self.assertEqual(transport.ids, ids)
            self.assertEqual(transport.uploads, 46)
            self.assertEqual(len(transport.pending),1)
            transport.close()
            self.assertEqual(list(Path(directory).iterdir()), [])

if __name__ == "__main__":
    unittest.main()
