"""Headless tests for the embedded Rasterio-driven inspector without live AWS."""
import asyncio
from types import SimpleNamespace
from unittest.mock import patch

from rich.text import Text
from textual.containers import Vertical
from textual.widgets import Static

from platform_tui.app import AwsBrowser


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
        "histogram": "▁▂▇▃▁",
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
    async def check():
        calls = []
        def remote(*args, **kwargs):
            calls.append(kwargs.copy())
            return sample_result(**kwargs)

        with patch("platform_tui.app.raster_preview", side_effect=remote):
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
    from platform_tui.preview import viewport_window

    whole = viewport_window(18293, 19691, zoom=1, has_overviews=True)
    assert whole.width == 18293
    assert whole.height == 19691
    zoomed = viewport_window(18293, 19691, zoom=4, center=(1., 1.), has_overviews=True)
    assert zoomed.width < whole.width
    assert zoomed.col_off + zoomed.width <= 18293
    assert zoomed.row_off + zoomed.height <= 19691
    no_ovr = viewport_window(18293, 19691, zoom=1, has_overviews=False)
    assert (no_ovr.width, no_ovr.height) == (2048, 2048)
