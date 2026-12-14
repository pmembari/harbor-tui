"""Independent STAC thumbnail pipeline tests (no external STAC or image downloads)."""
import asyncio
import base64
import io

import pytest
from PIL import Image

from tui_platform import stac_thumbnails as preview


def sample_item():
    return {
        "type": "Feature", "id": "test-item",
        "properties": {
            "renders": {"true_color": {"assets": ["red", "green", "blue"],
                                      "rescale": [[0, 10000]] * 3}}
        },
        "assets": {
            "red": {"href": "https://example.com/B04.tif", "type": "image/tiff"},
            "green": {"href": "https://example.com/B03.tif", "type": "image/tiff"},
            "blue": {"href": "https://example.com/B02.tif", "type": "image/tiff"},
            "visual": {"href": "https://example.com/TCI.tif", "type": "image/tiff"},
        },
    }


def test_public_asset_links_only():
    base = "https://example.com/collections/x/items/a"
    assert preview.public_url(base, "../preview.png") == "https://example.com/collections/x/preview.png"
    for href in (
        "file:///etc/passwd", "http://localhost:3000/a",
        "http://127.0.0.1/a", "http://192.168.10.2/a",
        "http://169.254.169.254/latest/meta-data",
        "http://user:password@example.com/private",
        "http://my-service.local/hello", "http://10.2.3.4/a",
    ):
        assert preview.public_url(base, href) is None


def test_visual_raster_and_render_extension_candidates():
    item = sample_item()
    paths = preview.candidates(item, "https://example.com/items/a")
    assert paths[0]["kind"] == "raster"
    assert paths[0]["assets"][0][0] == "visual"
    assert any([asset[0] for asset in path["assets"]] == ["red", "green", "blue"]
               for path in paths)
    assert any(path["render"].get("name") == "true_color" for path in paths)


def test_thumbnail_links_and_automatic_fallback():
    item = sample_item()
    item["links"] = [{"rel": "thumbnail", "href": "https://example.com/small.jpg"}]
    item["assets"]["thumbnail"] = {"roles": ["thumbnail"],
                                   "href": "https://example.com/small.png"}
    paths = preview.candidates(item, "https://example.com/items/a")
    assert paths[0]["kind"] == "image"
    assert paths[1]["kind"] == "image"
    assert any(path["kind"] == "raster" for path in paths)


def test_image_decode_and_resize():
    out = io.BytesIO()
    Image.new("RGB", (192, 48), "red").save(out, format="PNG")
    thumbnail = preview._decode_image(out.getvalue())
    assert thumbnail is not None
    with Image.open(io.BytesIO(thumbnail)) as image:
        assert image.size == (96, 96)
        assert image.getpixel((48, 48)) == (255, 0, 0)
    assert preview._decode_image(b"not an image") is None


def test_single_band_stretch_and_classification(monkeypatch):
    np = pytest.importorskip("numpy")
    array = np.ma.array(np.arange(96 * 96, dtype="uint16").reshape(1, 96, 96),
                        mask=False)
    monkeypatch.setattr(preview, "_raster_sample", lambda url: array)
    asset = {"href": "https://example.com/data.tif", "type": "image/tiff"}
    rendered = preview._raster_png([("data", asset, asset["href"])], {})
    assert rendered and Image.open(io.BytesIO(rendered)).size == (96, 96)
    cls = np.ma.array(np.ones((1, 96, 96), dtype="uint8"), mask=False)
    monkeypatch.setattr(preview, "_raster_sample", lambda url: cls)
    classified = preview._raster_png(
        [("classified", {**asset, "classification:classes":
                         [{"value": 1, "color_hint": "#00ff44"}]}, asset["href"])], {})
    assert Image.open(io.BytesIO(classified)).getpixel((3, 3)) == (0, 255, 68)


def test_histogram_based_bounds():
    asset = {"raster:bands": [{"histogram": {"min": 0, "max": 100,
             "buckets": [0] * 2 + [1] * 90 + [0] * 8}}]}
    bounds = preview._statistics_bounds(asset)
    assert bounds is not None and 0 <= bounds[0] < bounds[1] <= 100


def test_async_thumbnail_uri(monkeypatch):
    out = io.BytesIO()
    Image.new("RGB", (16, 16), "blue").save(out, format="PNG")
    monkeypatch.setattr(preview, "_cached_or_render", lambda item, url: out.getvalue())
    result = asyncio.run(preview.thumbnail_data_uri(sample_item(), "https://example.com/a"))
    assert result.startswith("data:image/png;base64,")
    decoded = base64.b64decode(result.split(",", 1)[1])
    assert decoded == out.getvalue()


def test_render_expression_evaluates_only_arithmetic():
    np = pytest.importorskip("numpy")
    values = {"b1": np.ma.array(np.array([[8.0]], dtype="float32")),
              "b2": np.ma.array(np.array([[4.0]], dtype="float32"))}
    ratio = preview._safe_arithmetic("(b1-b2)/(b1+b2)", values)
    assert ratio is not None and abs(float(ratio[0, 0]) - 1 / 3) < 1e-4
    for expression in ("__import__('os').system('echo hello')",
                       "b1.__class__", "open('/tmp/a')", "b1[0]", "b1 ** 99999"):
        assert preview._safe_arithmetic(expression, values) is None
