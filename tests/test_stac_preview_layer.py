"""Georeferenced STAC map overlay checks; all data is synthetic and local."""
import io

import pytest
from PIL import Image

np = pytest.importorskip("numpy")
rasterio = pytest.importorskip("rasterio")
from affine import Affine
from tui_platform.stac_preview_layer import composite_2d


def test_georeferenced_layer_warps_to_correct_map_location():
    base = Image.new("RGB", (256, 256), (20, 32, 45))
    buffer = io.BytesIO()
    Image.new("RGBA", (64, 64), (210, 45, 70, 255)).save(buffer, "PNG")
    layer = {
        "png": buffer.getvalue(), "crs": "EPSG:3857",
        "transform": tuple(Affine.translation(-400000, 400000) @
                           Affine.scale(12500, -12500))[:6],
    }
    out = composite_2d(base, layer, center=(0, 0), zoom=3, bearing=0,
                       fraction=1.0, opacity=0.8)
    assert out.size == base.size
    r, g, b = out.getpixel((128, 128))
    assert r > 100 and r > g and r > b
    assert out.getpixel((0, 0)) == (20, 32, 45)
    assert base.getpixel((128, 128)) == (20, 32, 45)


def test_overlay_preserves_map_camera_metadata():
    base = Image.new("RGB", (128, 128), (2, 4, 6))
    base.info["camera_center"] = [12.0, 40.0]
    buffer = io.BytesIO()
    Image.new("RGBA", (16, 16), (255, 0, 0, 255)).save(buffer, "PNG")
    layer = {
        "png": buffer.getvalue(), "crs": "EPSG:4326",
        "transform": tuple(Affine.translation(10, 42) @ Affine.scale(.25, -.25))[:6],
    }
    result = composite_2d(base, layer, center=(12, 40), zoom=7, bearing=20)
    assert result.info["camera_center"] == [12.0, 40.0]
