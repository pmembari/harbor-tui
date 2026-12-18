"""Regression checks for the default map presentation and pane arrangement."""
import ast
from pathlib import Path
import unittest

SOURCE = Path(__file__).resolve().parents[1] / "src" / "tui_platform"


class MapLayoutTests(unittest.TestCase):
    def setUp(self):
        self.aws = (SOURCE / "aws" / "app.py").read_text()
        self.stac = (SOURCE / "stac_browser.py").read_text()

    def test_map_widgets_use_native_graphics(self):
        node = next(n for n in ast.walk(ast.parse(self.aws))
                    if isinstance(n, ast.ClassDef) and n.name == "ClickableKitty")
        self.assertIn("TGPImage", [ast.unparse(b) for b in node.bases])
        self.assertIn('image_type = TGPImage if backend == "kitty"', self.stac)
        self.assertNotIn("IncrementalKittyMap", self.aws)
        self.assertNotIn("IncrementalKittyMap", self.stac)

    def test_inspector_precedes_map_in_same_layout_layer(self):
        self.assertLess(self.stac.index('with Vertical(id="stac-inspector")'),
                        self.stac.index('with Vertical(id="stac-left")'))
        self.assertIn("#stac-inspector { layer: base;", self.stac)
        self.assertIn("#stac-left { layer: base; width: 1fr;", self.stac)

    def test_compact_menu_keeps_dispatch_and_focus(self):
        self.assertIn("#geokit-menu Button { width: 100%; min-width: 7; height: 2;", self.aws)
        self.assertIn('self.app.schedule_control(command)', self.aws)
        self.assertIn('self.app.close_geokit_menu()', self.aws)
        for source in (self.aws, self.stac):
            self.assertNotIn("line-pad: 0;", source)


if __name__ == "__main__":
    unittest.main()
