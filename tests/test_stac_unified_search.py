"""End-to-end mocked STAC Item Search without external network access."""
import asyncio
from unittest.mock import AsyncMock, patch
from urllib.parse import parse_qs, urlsplit

from textual.widgets import Input, Static

from tui_platform.stac_browser import StacBrowser
from tui_platform.stac_spatial_search import normalize_search_datetime, search_result_summary
from tui_platform.workspace import PlatformWorkspace


def test_search_datetime_and_result_validation():
    assert normalize_search_datetime("2026-12-01/2026-12-03") == "2026-12-01/2026-12-03"
    assert normalize_search_datetime("2026-12-01T00:00:00Z/2026-12-03T23:59:59Z").startswith("2026-12-01")
    assert search_result_summary({"type":"FeatureCollection","features":[]})["empty"]
    assert search_result_summary({"type":"FeatureCollection","features":[
        {"type":"Feature","id":"a","geometry":None,"properties":{}}],"numberMatched":17}) == (
        {"returned":1,"matched":17,"empty":False})
    import pytest
    for invalid in ("2026-99-01", "2026-12-04/2026-12-01", "2026-12-01/2026-12-02/2026-12-03"):
        with pytest.raises(ValueError):
            normalize_search_datetime(invalid)
    with pytest.raises(ValueError):
        search_result_summary({"collections":[{"id":"sentinel-2"}]})


def test_combined_location_dates_cloud_and_collection_item_search():
    async def scenario():
        item = {"type":"Feature", "id":"scene-1", "collection":"sentinel-2-l2a",
                "properties":{"datetime":"2026-12-02T10:00:00Z","eo:cloud_cover":8},
                "geometry":{"type":"Polygon","coordinates":[[
                    [51.0,35.6],[51.1,35.6],[51.1,35.7],[51.0,35.7],[51.0,35.6]]]},
                "assets":{}}
        result = {"type":"FeatureCollection","features":[item], "numberMatched":1,
                  "links":[]}
        calls = []
        async def fake_fetch(url, **kwargs):
            calls.append((url, kwargs.get("method","GET"),kwargs.get("json_body")))
            return result
        async def fake_geo(query, **kwargs):
            assert query == "Tehran, Iran"
            return {"bbox":[51.08,35.56,51.61,35.83],"label":"Tehran, Iran"}
        with patch("tui_platform.aws.app.native_backend", return_value="classic"), (
             patch("tui_platform.stac_browser.geocode_place", side_effect=fake_geo)), (
             patch("tui_platform.stac_browser.fetch_stac", side_effect=fake_fetch)):
            app=PlatformWorkspace()
            async with app.run_test(size=(140,50)) as pilot:
                app.switch_platform("stac")
                browser=app.query_one(StacBrowser)
                browser.query_one("#stac-search-url",Input).value="https://example.test/search"
                browser.query_one("#stac-location",Input).value="Tehran, Iran"
                browser.query_one("#stac-collections",Input).value="sentinel-2-l2a"
                browser.query_one("#stac-datetime",Input).value="2026-12-01/2026-12-03"
                browser.query_one("#stac-cloud",Input).value="20"
                browser.search_url="https://example.test/search"
                await browser._resolve_item_search_location()
                camera=(tuple(browser.map_center),browser.map_zoom,browser.map_percent)
                await browser._execute_item_search(browser._search_generation)
                await pilot.pause()
                assert calls
                parsed=parse_qs(urlsplit(calls[0][0]).query)
                assert parsed["collections"]==["sentinel-2-l2a"]
                assert parsed["datetime"]==["2026-12-01/2026-12-03"]
                assert parsed["bbox"]==["51.08,35.56,51.61,35.83"]
                assert "eo:cloud_cover" in parsed["query"][0]
                assert browser.document["features"][0]["id"]=="scene-1"
                assert browser.map_doc["features"][0]["id"]=="scene-1"
                assert (tuple(browser.map_center),browser.map_zoom,browser.map_percent)==camera
                assert "1 matched" in str(browser.query_one("#stac-search-progress",Static).render())
                assert browser.query_one("#stac-search-cancel").disabled
    asyncio.run(scenario())


def test_no_results_and_failure_preserve_previous_search_state():
    async def scenario():
        empty={"type":"FeatureCollection","features":[],"links":[]}
        with patch("tui_platform.aws.app.native_backend", return_value="classic"):
            app=PlatformWorkspace()
            async with app.run_test(size=(130,45)) as pilot:
                app.switch_platform("stac")
                browser=app.query_one(StacBrowser)
                browser.query_one("#stac-search-url",Input).value="https://example.test/search"
                browser.search_url="https://example.test/search"
                with patch("tui_platform.stac_browser.fetch_stac",new_callable=AsyncMock,return_value=empty):
                    await browser._execute_item_search(browser._search_generation)
                assert browser.document["features"]==[]
                assert "No matching" in str(browser.query_one("#stac-search-progress",Static).render())
                original=browser.document
                with patch("tui_platform.stac_browser.fetch_stac",side_effect=ValueError("Invalid STAC filter")):
                    await browser._execute_item_search(browser._search_generation)
                assert browser.document is original
                assert "Search failed" in str(browser.query_one("#stac-search-progress",Static).render())
                browser._cancel_item_search()
                assert "cancelled" in str(browser.query_one("#stac-search-progress",Static).render())
                await pilot.pause()
    asyncio.run(scenario())
