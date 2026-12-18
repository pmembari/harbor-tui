"""Regression tests for the map-first controls; no live cloud needed."""
import unittest
from tui_platform.aws.geokit_menu import action_groups, panel_groups, map_cells, viewport_pixels


class GeoKitMenuTest(unittest.TestCase):
    def commands(self, context, bands=3):
        groups = action_groups(context, bands)
        self.assertLessEqual(len(groups), 7)
        self.assertTrue(all(0 < len(entries) <= 10 for _, entries in groups))
        return {key: (label, enabled) for _, entries in groups for key, label, enabled in entries}

    def test_native_terrain_controls(self):
        actions = self.commands({"renderer": "kitty", "terrain_mode": "3D", "dem_path": "public:Auto",
                                 "maplibre_zoom_offset": -4, "band": 2})
        for key in ("raster-zoom-in", "raster-zoom-out", "raster-fit", "raster-terrain-rotate",
                    "raster-terrain-height", "raster-band-prev", "raster-band-next"):
            self.assertTrue(actions[key][1])
        self.assertEqual(actions["raster-terrain-mode"][0], "Switch to 2D")

    def test_classic_and_aoi(self):
        actions = self.commands({"renderer": "classic", "band": 1})
        self.assertFalse(actions["raster-terrain-mode"][1])
        self.assertFalse(actions["raster-aoi-export"][1])
        self.assertFalse(actions["raster-band-prev"][1])
        actions = self.commands({"renderer": "kitty", "aoi": [(0, 0), (1, 0), (1, 1)]})
        self.assertTrue(actions["raster-aoi-export"][1])

    def test_every_settings_panel_accessible(self):
        keys = {key for _, entries in panel_groups() for key, _, _ in entries}
        self.assertEqual(keys, {"geokit-panel-" + name for name in
                               ("layers", "terrain", "display", "aoi", "filter", "info", "hide")})

    def test_viewport_uses_all_map_cells_and_preserves_aspect(self):
        self.assertEqual(map_cells(203, 53), (203, 53))
        self.assertEqual(viewport_pixels((203, 53), (9, 18)), (1827, 954))
        width, height = viewport_pixels((400, 60), (9, 18))
        self.assertEqual(width, 1920)
        self.assertAlmostEqual(width / height, 3600 / 1080, places=2)
        self.assertEqual(map_cells(0, 0, 3), (1, 1))


if __name__ == "__main__":
    unittest.main()
