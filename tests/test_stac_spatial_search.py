"""Offline regression tests for the spatial and temporal STAC search UI."""
import asyncio
import json
from unittest.mock import patch

import pytest
from textual.widgets import Input, Select, TextArea

from tui_platform.stac_spatial_search import (
    bbox_feature, bbox_string, date_filter, geocode_place, grid_bbox,
    validate_bbox, zoom_for_bbox,
)
from tui_platform.stac_browser import StacBrowser, StacDateCalendar, fetch_stac
from tui_platform.workspace import PlatformWorkspace


def test_bbox_wgs84_validation_and_antimeridian_geometry():
    assert bbox_string([12.3, 41.8, 12.7, 42]) == "12.3,41.8,12.7,42"
    assert bbox_feature([12, 41, 13, 42])["geometry"]["type"] == "Polygon"
    assert bbox_feature([170, -10, -170, 10])["geometry"]["type"] == "MultiPolygon"
    for invalid in ("1,2,3", "0,95,10,99", "1,nan,3,4", "1,4,3,2", "0,0,0,1"):
        with pytest.raises(ValueError):
            validate_bbox(invalid)
    assert 0 < zoom_for_bbox([12.3, 41.8, 12.7, 42]) <= 17


def test_visible_map_bbox_comes_from_rendered_pixel_grid():
    grid = [
        [[10, 40], [12, 40], [14, 40]],
        [[10, 41], [12, 41], [14, 41]],
        [[10, 42], [12, 42], [14, 42]],
    ]
    assert grid_bbox(grid) == [10, 40, 14, 42]
    with pytest.raises(ValueError):
        grid_bbox(None)


def test_date_modes_make_stac_valid_datetimes():
    assert date_filter("single", ["2026-07-15"]) == "2026-07-15"
    assert date_filter("range", ["2026-07-02", "2026-07-15"]) == (
        "2026-07-02T00:00:00Z/2026-07-15T23:59:59.999Z")
    assert date_filter("multiple", ["2026-07-15", "2026-07-02", "2026-07-15"]) == (
        "2026-07-02,2026-07-15")
    with pytest.raises(ValueError):
        date_filter("range", ["2026-07-15"])
    with pytest.raises(ValueError):
        date_filter("multiple", ["2026-07-%02d" % (x+1) for x in range(32)])
    with pytest.raises(ValueError):
        date_filter("single", ["2026-13-15"])


def test_explicit_nominatim_lookup_has_bounded_results_and_agent():
    class FakeResponse:
        def raise_for_status(self): pass
        def json(self):
            return [{"boundingbox": ["41.80", "42.00", "12.30", "12.70"],
                     "display_name": "Rome, Lazio, Italy"}]

    class FakeClient:
        async def get(self, url, *, params, headers):
            assert url.endswith("/search")
            assert params["q"] == "Rome, Italy"
            assert params["limit"] == 1
            assert headers["User-Agent"].startswith("TUI-Platform")
            return FakeResponse()

    result = asyncio.run(geocode_place("Rome, Italy", client=FakeClient()))
    assert result["bbox"] == [12.3, 41.8, 12.7, 42]
    with pytest.raises(ValueError):
        asyncio.run(geocode_place(" ", client=FakeClient()))


def test_stac_post_search_uses_intersects_and_does_not_redirect():
    class FakeResponse:
        status_code = 200
        headers = {}
        def raise_for_status(self): pass
        async def aiter_bytes(self):
            yield json.dumps({"type":"FeatureCollection","features":[]}).encode()

    class FakeStream:
        async def __aenter__(self): return FakeResponse()
        async def __aexit__(self, *_): pass

    class FakeClient:
        def stream(self, method, url, **kwargs):
            assert method == "POST"
            assert url == "https://example.test/search"
            assert kwargs["json"]["intersects"]["type"] == "Polygon"
            return FakeStream()

    data = asyncio.run(fetch_stac(
        "https://example.test/search", client=FakeClient(), method="POST",
        json_body={"intersects": bbox_feature([1, 2, 3, 4])["geometry"]}))
    assert data["features"] == []


def test_single_screen_calendar_and_search_controls_are_connected():
    async def scenario():
        with patch("tui_platform.aws.app.native_backend", return_value="classic"):
            app = PlatformWorkspace()
            async with app.run_test() as pilot:
                browser = app.query_one(StacBrowser)
                app.switch_platform("stac")
                assert browser.query_one("#stac-address")
                assert browser.query_one("#stac-url", Input).value.startswith("https://")
                assert browser.query_one("#stac-search").display is False
                browser.query_one("#stac-search").display = True
                from tui_platform.chromium_controls import ChromiumControlStrip
                search_strip = browser.query_one("#chromium-stac-search-controls", ChromiumControlStrip)
                assert search_strip.group == "stac_search"
                assert not search_strip.display  # Textual fallback in CI
                calendar = browser.query_one(StacDateCalendar)
                calendar.open("multiple", "2026-07-04,2026-07-10")
                assert calendar.display
                assert len(calendar.selected) == 2
                browser._apply_calendar_dates("range", ["2026-07-04", "2026-07-10"])
                assert browser.query_one("#stac-datetime", Input).value.startswith("2026-07-04")
                assert browser.query_one("#stac-date-mode", Select).value == "range"
                browser.query_one("#stac-search-url", Input).value = "https://example.test/search"
                browser.query_one("#stac-bbox", Input).value = "12,41,13,42"
                browser.query_one("#stac-limit", Input).value = "50"
                browser.search_url = "https://example.test/search"
                browser.search_post_url = "https://example.test/search"
                browser._search_area_bbox = [12, 41, 13, 42]
                browser._search_polygon = bbox_feature([12,41,13,42])["geometry"]
                url, body = browser._search_request()
                assert url == "https://example.test/search"
                assert body["intersects"]["type"] == "Polygon"
                assert body["limit"] == 50
                browser.search_post_url = ""
                url, body = browser._search_request()
                assert body is None and "bbox=12%2C41%2C13%2C42" in url
                # Existing AOI / WKT polygons are also valid search geometries.
                browser._search_polygon = None
                browser.aoi_polygons = []
                browser.query_one("#stac-aoi-input", TextArea).text = (
                    "POLYGON ((12 41, 13 41, 13 42, 12 42, 12 41))")
                with patch.object(browser, "_refresh_map_view"):
                    browser._search_drawn_aoi()
                assert browser._search_polygon["type"] == "Polygon"
                assert browser.query_one("#stac-bbox", Input).value == "12,41,13,42"
                calendar.display = False
                await pilot.pause()

    asyncio.run(scenario())
