"""Offline regression checks for the STAC selection and layer composition path."""
import unittest
from unittest.mock import patch

from PIL import Image

from tui_platform.stac import tiles
from tui_platform.stac.preview_layer import compose_layers
from tui_platform.stac.asset_access import selected_candidates


def geometry():
    return {"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {}, "geometry": {
            "type": "Polygon", "coordinates": [[[-1,-1],[-1,1],[1,1],[1,-1],[-1,-1]]]}}
    ]}


class TestStacLayerPerformance(unittest.TestCase):
    def test_selection_repaints_without_tiles_or_camera_recalculation(self):
        with patch.object(tiles, "tile", return_value=Image.new("RGB",(256,256),"#345678")) as request:
            base = tiles.render_background(geometry(), 5, 0, (0,0), (1000,700),
                                          False, 1, [(-1,-1),(1,1)])
            count = request.call_count
            grid = base.info["aoi_grid"]
            picked = tiles.paint_footprints(base, geometry())
            empty = {"type":"FeatureCollection","features":[]}
            for _ in range(20):
                cleared = tiles.paint_footprints(base, empty)
                picked = tiles.paint_footprints(base, geometry())
            assert request.call_count == count
            assert picked.info["aoi_grid"] is grid
            assert picked.info["camera_center"] == [0,0]
            assert picked.getpixel((500,350)) != cleared.getpixel((500,350))
            assert base.getpixel((500,350)) == cleared.getpixel((500,350))

    def test_layer_order_visibility_opacity_and_nodata(self):
        base = Image.new("RGB",(4,4),(0,0,200))
        base.info["camera_center"] = [12,42]
        red = Image.new("RGBA",(4,4),(200,0,0,255))
        green = Image.new("RGBA",(4,4),(0,200,0,255))
        green.putpixel((0,0),(0,200,0,0))
        below = compose_layers(base, [(red,1),(green,1)],"below",1)
        assert below.getpixel((1,1)) == (0,200,0)
        assert below.getpixel((0,0)) == (200,0,0)
        above = compose_layers(base, [(red,1)],"above",.5)
        assert above.getpixel((1,1)) == (100,0,100)
        hidden = compose_layers(base, [(red,1)],"hidden",1)
        assert hidden.getpixel((1,1)) == (200,0,0)
        assert hidden.info["camera_center"] == [12,42]
        assert compose_layers(base, [(red,1),(green,0)],"below",1).getpixel((1,1)) == (200,0,0)
        assert compose_layers(base, [(green,1),(red,1)],"below",1).getpixel((1,1)) == (200,0,0)

    def test_automatic_list_never_uses_cog_fallback(self):
        item={"assets":{"B04":{"href":"https://example.com/red.tif","type":"image/tiff"},
                        "thumbnail":{"href":"https://example.com/preview.png","roles":["thumbnail"]}}}
        options=selected_candidates(item,"https://example.com/items/a","list-image")
        assert len(options)==1 and options[0]["kind"]=="image"
        item["assets"].pop("thumbnail")
        assert not selected_candidates(item,"https://example.com/items/a","list-image")
        assert selected_candidates(item,"https://example.com/items/a","cog")


if __name__ == "__main__":
    unittest.main()
