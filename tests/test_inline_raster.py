"""Headless tests for the embedded Rasterio-driven inspector without live AWS."""
import asyncio
from types import SimpleNamespace
from unittest.mock import patch, AsyncMock

from rich.text import Text
from textual.containers import Vertical
from textual.widgets import Static

from platform_tui.aws.app import AwsBrowser


class FakeCloud:
    profile = "testing"
    region = "eu-west-1"
    endpoint = "https://s3.example.invalid"
    session = SimpleNamespace(region_name="eu-west-1")
    initial_bucket = ""

    def buckets(self):
        return []


def sample_result(**kwargs):
    return {
        "raster": Text("▀▀▀\n"),
        "legend": Text("Viridis | 2% stretch"),
        "histogram": {"counts": [3, 5, 9, 7] * 8, "edges": [i / 32 for i in range(33)]},
        "pixels": None,
        "raster_stats": {
            "min": 0.0, "max": 1.0, "mean": 0.5,
            "median": 0.5, "stddev": 0.25, "valid": 6,
            "coverage": 100.0, "display_min": 0.0, "display_max": 1.0,
        },
        "raster_info": {
            "band": kwargs.get("band", 1), "bands": 3,
            "width": 2048, "height": 1024, "crs": "EPSG:4326",
            "dtype": "float32", "compression": "deflate",
            "nodata": -9999, "block": [256, 256],
            "overviews": [2, 4, 8], "bounds": [0., 0., 10., 10.],
            "window": [0, 0, 2048, 1024],
        },
        "bytes_fetched": 262144,
    }


def test_preview_is_embedded_and_zoom_requests_a_new_window():
    import pytest
    pytest.importorskip("affine")  # Raster extras are optional in the core CLI test environment.
    async def check():
        calls = []
        def remote(*args, **kwargs):
            calls.append(kwargs.copy())
            return sample_result(**kwargs)

        with patch("platform_tui.aws.app.raster_preview", side_effect=remote), \
             patch("platform_tui.aws.app.load_isolated", new_callable=AsyncMock) as initial_load:
            initial_load.return_value = (object(), 0)
            app = AwsBrowser(FakeCloud())
            async with app.run_test(size=(140, 50)) as pilot:
                await pilot.pause()
                app.mode = "objects"
                app.bucket = "example"
                app.selected = {"kind": "object", "key": "path/dataset.tif", "size": 1_000_000}
                await app.preview_file()
                assert app.query_one("#raster-inspector", Vertical).display
                assert not app.query_one("#metadata", Static).display
                assert len(calls) == 1
                assert calls[-1]["zoom"] == 1.0
                await app.raster_action("raster-zoom-in")
                assert calls[-1]["zoom"] == 2.0
                assert len(calls) == 2
                await app.raster_action("raster-pan-right")
                assert len(calls) == 3
                assert calls[-1]["center"][0] > 0.5
                await app.raster_action("raster-band-next")
                assert calls[-1]["band"] == 2
                app.close_raster()
                assert not app.query_one("#raster-inspector", Vertical).display
                assert app.query_one("#metadata", Static).display
    asyncio.run(check())


def test_viewport_bounds_when_rasterio_installed():
    import pytest
    pytest.importorskip("rasterio")
    from platform_tui.aws.preview import viewport_window

    whole = viewport_window(18293, 19691, zoom=1, has_overviews=True)
    assert whole.width == 18293
    assert whole.height == 19691
    zoomed = viewport_window(18293, 19691, zoom=4, center=(1., 1.), has_overviews=True)
    assert zoomed.width < whole.width
    assert zoomed.col_off + zoomed.width <= 18293
    assert zoomed.row_off + zoomed.height <= 19691
    no_ovr = viewport_window(18293, 19691, zoom=1, has_overviews=False)
    assert (no_ovr.width, no_ovr.height) == (18293, 19691)


def test_remote_rasterio_preview_uses_only_s3_byte_ranges():
    """Exercise Rasterio + the custom seekable S3 reader, never a full GET."""
    import io
    import pytest
    np = pytest.importorskip("numpy")
    rasterio = pytest.importorskip("rasterio")
    from rasterio.io import MemoryFile
    from rasterio.enums import Resampling
    from platform_tui.aws.preview import raster_preview

    values = np.linspace(0, 1, 512 * 512, dtype="float32").reshape((512, 512))
    with MemoryFile() as mem:
        with mem.open(driver="GTiff", width=512, height=512, count=1,
                      dtype="float32", compress="deflate", tiled=True,
                      blockxsize=128, blockysize=128, crs="EPSG:4326",
                      transform=rasterio.transform.from_bounds(0, 0, 1, 1, 512, 512)) as writer:
            writer.write(values, 1)
            writer.build_overviews([2, 4], Resampling.average)
        content = bytes(mem.getbuffer())

    class Body(io.BytesIO):
        pass

    class FakeStorage:
        def __init__(self):
            self.ranges = []

        def request(self, operation, **kwargs):
            if operation == "head_object":
                return {"ContentLength": len(content), "ETag": '"stable"'}
            assert operation == "get_object"
            assert kwargs.get("IfMatch") == '"stable"'
            assert kwargs.get("Range", "").startswith("bytes=")
            begin, end = [int(x) for x in kwargs["Range"][6:].split("-")]
            assert begin <= end < len(content)
            self.ranges.append((begin, end))
            return {
                "ContentRange": f"bytes {begin}-{end}/{len(content)}",
                "Body": Body(content[begin:end+1]),
            }

    storage = FakeStorage()
    first = raster_preview(storage, "bucket", "test.tif", width=64, height=48)
    assert storage.ranges
    assert first["raster_info"]["band"] == 1
    assert first["raster_info"]["crs"] == "EPSG:4326"
    assert first["raster_stats"]["valid"] > 0
    assert len(first["histogram"]["counts"]) == 32
    assert len(first["histogram"]["edges"]) == 33
    first_window = first["raster_info"]["window"]

    second = raster_preview(storage, "bucket", "test.tif", width=64, height=48,
                            zoom=4.0, center=(0.7, 0.6))
    window = second["raster_info"]["window"]
    assert window[2] < first_window[2]
    assert window[3] < first_window[3]
    assert second["raster_stats"]["valid"] > 0
