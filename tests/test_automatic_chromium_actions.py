"""Chromium SVG button coverage across STAC, S3, GeoKit and contextual menus."""
import asyncio
from unittest.mock import patch

import pytest
from textual.widgets import Button

from tui_platform.chromium_controls import (
    BUTTON_SETS, ChromiumControlStrip, icon_for_action, display_label,
    markup_for_icons, render_html,
)
from tui_platform.stac_browser import StacBrowser, StacHoverMenu
from tui_platform.stac_graphic import PAGE_HTML
from tui_platform.workspace import PlatformWorkspace


def test_contextual_button_icons_are_specific_and_offline():
    expected = {
        "stac-list-tab": "grid",
        "stac-page-prev": "arrow-left",
        "stac-page-next": "arrow-right",
        "stac-aoi-reproject": "refresh",
        "stac-preview-test": "shield",
        "stac-inspector-close": "close",
        "raster-provider-osm": "map",
        "raster-terrain-load": "folder",
        "raster-aoi-export": "map",
    }
    for action, icon in expected.items():
        assert icon_for_action(action) == icon
    html = render_html("auto", [
        ("open", "Open", "folder", "primary"),
        ("stac-page-prev", "Previous", "arrow-left", "utility"),
    ])
    assert "stac-page-prev" in html
    assert "aria-label" in html
    assert "stroke-width" in html
    menu = render_html("auto", [
        ("stac-menu-fit", "Fit selected", "maximize", "utility"),
        ("stac-menu-clear", "Clear", "trash", "utility"),
    ], vertical=True)
    assert 'class="bar vertical"' in menu
    assert "flex-direction:column" in menu
    assert "<script src=" not in menu
    assert "https://cdn" not in menu


def test_stac_inspector_decorates_dynamic_actions_instead_of_one_shortlist():
    assert "MutationObserver(decorateButtons)" in PAGE_HTML
    assert "icon=icon||'zap'" in PAGE_HTML
    assert "b.insertAdjacentHTML('afterbegin'" in PAGE_HTML
    assert "asset-layer" in PAGE_HTML
    assert "asset-preview" in PAGE_HTML


def test_live_textual_buttons_are_preserved_for_keyboard_fallback():
    async def scenario():
        with patch("tui_platform.aws.app.native_backend", return_value="classic"):
            app = PlatformWorkspace()
            async with app.run_test(size=(140, 50)) as pilot:
                app.switch_platform("stac")
                browser = app.query_one(StacBrowser)
                browser.query_one("#stac-search").display = True
                browser.query_one("#stac-inspector").display = True
                await pilot.pause()
                groups = {
                    "stac-inspector-tabs-icons": 5,
                    "stac-pages-icons": 2,
                    "stac-selection-icons": 3,
                    "stac-info-icons": 4,
                    "stac-aoi-import-icons": 2,
                    "stac-aoi-transform-icons": 2,
                    "stac-aoi-export-icons": 3,
                    "stac-preview-actions-icons": 3,
                }
                for identifier, count in groups.items():
                    strip = browser.query_one("#"+identifier, ChromiumControlStrip)
                    assert strip.group == "auto"
                    assert not strip.display
                    assert len(list(strip._native_buttons())) == count
                    for native in strip._native_buttons():
                        assert native.display
                assert len(browser.query(ChromiumControlStrip)) >= 15
                assert browser.query_one("#stac-inspector-close", Button).display
                browser.query_one("#stac-info-tab", Button).press()
                await pilot.pause()
                assert browser.query_one("#stac-info-panel").display
                browser.query_one("#stac-list-tab", Button).press()
                await pilot.pause()
                assert browser.query_one("#stac-list-panel").display

    asyncio.run(scenario())


def test_menu_reopening_never_duplicates_native_and_chromium_controls():
    async def scenario():
        with patch("tui_platform.aws.app.native_backend", return_value="classic"):
            app = PlatformWorkspace()
            async with app.run_test(size=(140, 50)) as pilot:
                app.switch_platform("stac")
                browser = app.query_one(StacBrowser)
                menu = browser.query_one("#stac-menu-items", StacHoverMenu)
                strip = menu.query_one(ChromiumControlStrip)
                menu._set_open(True)
                assert any(button.display for button in strip._native_buttons())
                # Simulate the point at which the Chromium snapshot is ready.
                strip.page = object()
                strip.display = True
                menu._set_open(False)
                menu._set_open(True)
                assert strip.display
                assert all(not button.display for button in strip._native_buttons())
                strip.page = None
                await pilot.pause()

    asyncio.run(scenario())


def test_browser_svg_action_hitboxes():
    pytest.importorskip("playwright")
    from playwright.async_api import async_playwright

    async def scenario():
        async with async_playwright() as driver:
            browser = await driver.chromium.launch(headless=True)
            page = await browser.new_page(viewport={"width":850, "height":44})
            try:
                html = render_html("auto", [
                    ("stac-aoi-reproject","Reproject WKT","refresh","utility"),
                    ("stac-aoi-to-geojson","To GeoJSON","layers","utility"),
                    ("stac-aoi-search-bbox","Search bbox","search","primary"),
                ])
                await page.set_content(html)
                assert await page.locator("button svg").count() == 3
                box = await page.locator('[data-control="stac-aoi-to-geojson"]').bounding_box()
                coords = [box["x"]+box["width"]/2, box["y"]+box["height"]/2]
                hit = await page.evaluate("(p)=>window.toolbarHit(p)", coords)
                assert hit == "stac-aoi-to-geojson"
            finally:
                await browser.close()

    asyncio.run(scenario())


def test_dynamic_labels_drop_duplicate_arrow_glyphs():
    assert display_label("stac-page-prev", "‹ Previous") == "Previous"
    assert display_label("stac-page-next", "Next") == "Next"
    assert display_label("stac-inspector-close", "×") == "Close"


def test_compact_chromium_map_menu_has_visible_last_action():
    pytest.importorskip("playwright")
    from playwright.async_api import async_playwright

    async def scenario():
        async with async_playwright() as driver:
            browser = await driver.chromium.launch(headless=True)
            page = await browser.new_page(viewport={"width":160,"height":210})
            try:
                menu = render_html("auto", [
                    ("stac-map-2d", "2D map", "map", "utility"),
                    ("stac-map-3d", "3D globe", "globe", "utility"),
                    ("stac-map-rotate", "Rotate", "refresh", "utility"),
                    ("stac-map-pitch", "Pitch", "settings", "utility"),
                    ("stac-map-height", "Height", "settings", "utility"),
                ], vertical=True)
                await page.set_content(menu)
                assert await page.locator("button svg").count() == 5
                box = await page.locator('[data-control="stac-map-height"]').bounding_box()
                assert box["y"] + box["height"] <= 210
                hit = await page.evaluate("(p)=>window.toolbarHit(p)", [
                    box["x"]+box["width"]/2, box["y"]+box["height"]/2
                ])
                assert hit == "stac-map-height"
            finally:
                await browser.close()

    asyncio.run(scenario())
