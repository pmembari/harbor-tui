"""Chromium calendar, collection coverage and stable map layout regressions."""
import asyncio
from datetime import date
from unittest.mock import patch

import pytest
from textual.widgets import Input, Select

from tui_platform.stac_calendar_graphic import ChromiumCalendarSurface, render_calendar_html
from tui_platform.stac_spatial_search import (
    calendar_date_bounds, collection_date_bounds, mission_start,
    parse_calendar_dates,
)
from tui_platform.stac_browser import StacBrowser, StacDateCalendar
from tui_platform.workspace import PlatformWorkspace


def test_collection_extent_precedes_mission_launch_and_caps_today():
    today = date(2026, 12, 14)
    collection = {
        "type":"Collection", "id":"sentinel-2-l2a",
        "extent":{"temporal":{"interval":[
            ["2015-06-27T00:00:00Z", None],
            ["2020-01-01T00:00:00Z", "2024-12-31T23:59:59Z"],
        ]}}
    }
    assert collection_date_bounds(collection, today=today) == (
        "2015-06-27", "2026-12-14", "STAC collection extent")
    assert calendar_date_bounds([collection], today=today)["min"] == "2015-06-27"
    assert mission_start("sentinel-1-grd") == "2014-04-03"
    assert mission_start("sentinel-2-l2a") == "2015-06-23"
    assert collection_date_bounds({"id":"sentinel-2-l2a"}, today=today) == (
        "2015-06-23", "2026-12-14", "Mission launch fallback")
    assert calendar_date_bounds([], today=today)["source"].startswith("No collection")
    assert parse_calendar_dates("range", "2015-07-01T00:00:00Z/2016-01-03T23:59:59Z") == [
        "2015-07-01", "2016-01-03"]


def test_chromium_calendar_is_local_offline_and_uses_real_svg_icons():
    html = render_calendar_html()
    assert 'role="dialog"' in html and 'aria-modal="false"' in html
    assert "window.calendarSet" in html
    assert "window.calendarEvents" in html
    assert "Entire extent" in html
    assert "fill=\"none\"" in html
    assert "<script src=" not in html
    assert "https://cdn" not in html


def test_chromium_calendar_days_range_and_year_dropdown():
    pytest.importorskip("playwright")
    from playwright.async_api import async_playwright

    async def scenario():
        async with async_playwright() as driver:
            browser = await driver.chromium.launch(headless=True)
            page = await browser.new_page(viewport={"width":380,"height":420})
            try:
                await page.set_content(render_calendar_html())
                await page.evaluate("""(data)=>window.calendarSet(data)""", {
                    "min":"2015-06-27", "max":"2026-12-14",
                    "label":"sentinel-2-l2a", "source":"STAC collection extent",
                    "mode":"range", "selected":[],
                    "viewDate":"2015-06-01",
                })
                assert await page.locator("#year-button").inner_text() == "2015  ▾"
                assert await page.locator("button[aria-label='2015-06-26']").is_disabled()
                assert await page.locator("button[aria-label='2015-06-27']").is_enabled()
                await page.locator("button[aria-label='2015-06-27']").click()
                await page.locator("button[aria-label='2015-06-30']").click()
                await page.locator("#apply").click()
                events = await page.evaluate("window.calendarEvents.splice(0)")
                assert events == [{"type":"apply", "mode":"range",
                                   "days":["2015-06-27","2015-06-30"]}]
                await page.locator("#year-button").click()
                assert await page.locator("#year-menu button").count() == 12
                await page.locator("#year-menu button").first.click()
                assert await page.locator("#year-button").inner_text() == "2026  ▾"
                assert (await page.screenshot(type="png")).startswith(b"\\x89PNG".replace(b"\\x89", bytes([137])))
                await page.locator("#cancel").click()
                assert await page.evaluate("window.calendarEvents.splice(0)") == [{"type":"close"}]
            finally:
                await browser.close()

    asyncio.run(scenario())


def test_calendar_popover_does_not_change_map_or_results_geometry():
    async def scenario():
        with patch("tui_platform.aws.app.native_backend", return_value="classic"):
            app = PlatformWorkspace()
            async with app.run_test(size=(125, 45)) as pilot:
                browser = app.query_one(StacBrowser)
                app.switch_platform("stac")
                browser.query_one("#stac-search").display = True
                await pilot.pause()
                body = browser.query_one("#stac-body")
                map_widget = browser.query_one("#stac-map")
                panel = browser.query_one("#stac-inspector")
                before = (body.region, map_widget.region, panel.region)
                browser.document = {
                    "type":"Collection", "id":"sentinel-2-l2a",
                    "extent":{"temporal":{"interval":[["2015-06-27T00:00:00Z",None]]}},
                }
                browser._open_acquisition_calendar()
                await pilot.pause()
                popup = browser.query_one(StacDateCalendar)
                assert popup.display
                assert not popup.query_one(ChromiumCalendarSurface).display
                assert popup.bounds["min"] == "2015-06-27"
                assert popup.bounds["max"] == date.today().isoformat()
                assert (body.region,map_widget.region,panel.region) == before
                popup.selected = {"2025-01-01", "2025-01-15"}
                popup.mode = "range"
                popup._apply()
                assert not popup.display
                assert browser.query_one("#stac-datetime", Input).value.startswith("2025-01-01")
                assert browser.query_one("#stac-date-mode", Select).value == "range"
                await pilot.pause()
                assert (body.region,map_widget.region,panel.region) == before

    asyncio.run(scenario())
