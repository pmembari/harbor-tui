"""Headless Chromium SVG controls and native-Textual fallback regression tests."""
import asyncio
from unittest.mock import patch

import pytest
from textual.widgets import Button

from tui_platform.chromium_controls import (
    BUTTON_SETS, ChromiumControlStrip, render_html, svg_icon,
)
from tui_platform.stac_graphic import PAGE_HTML
from tui_platform.workspace import PlatformWorkspace
from tui_platform.context_actions import ContextActions


def test_all_control_groups_are_local_svg_and_have_accessible_titles():
    for group in ("top", "stac", "stac_search", "auth", "s3", "harbor", "stac_profiles",
                  "context_aws", "context_harbor", "context_stac", "context_code"):
        html = render_html(group)
        assert "<script src=" not in html and "https://cdn" not in html
        assert 'role="toolbar"' in html
        assert "aria-label" in html
        assert "window.toolbarHit" in html
        assert "stroke-width" in html
        assert "<svg" in svg_icon(BUTTON_SETS[group][0][2])
        for identifier, label, name, _ in BUTTON_SETS[group]:
            assert identifier in html
            assert name


def test_lazy_asset_buttons_and_static_stac_buttons_have_vector_icons():
    assert "MutationObserver(decorateButtons)" in PAGE_HTML
    assert "has-svg-icon" in PAGE_HTML
    assert "asset-layer" in PAGE_HTML
    assert "asset-preview" in PAGE_HTML


def test_textual_fallback_keeps_actions_clickable_in_classic_terminal():
    async def scenario():
        with patch("tui_platform.aws.app.native_backend", return_value="classic"):
            app = PlatformWorkspace()
            async with app.run_test() as pilot:
                await pilot.pause()
                top = app.query_one("#chromium-toolbar", ChromiumControlStrip)
                assert not top.display
                assert app.query_one("#bar-platform").display
                assert app.query_one("#stac-open", Button).display
                # Both the bitmap and fallback routes dispatch the same event.
                top._press_native("harbor-platform")
                await pilot.pause()
                assert app.active_platform == "harbor"
                top._press_native("stac-open")
                await pilot.pause()
                assert app.active_platform == "stac"
                stac = app.query_one("#chromium-stac-controls", ChromiumControlStrip)
                stac._press_native("stac-search-toggle")
                await pilot.pause()
                assert app.query_one("#stac-search").display

    asyncio.run(scenario())


def test_chromium_renders_svg_and_hit_tests_real_buttons():
    pytest.importorskip("playwright")
    from playwright.async_api import async_playwright

    async def scenario():
        async with async_playwright() as driver:
            browser = await driver.chromium.launch(headless=True)
            page = await browser.new_page(viewport={"width": 1000, "height": 46})
            try:
                await page.set_content(render_html("top"))
                assert await page.locator("button svg").count() == len(BUTTON_SETS["top"])
                await page.evaluate("window.toolbarSet({active:'stac',auth:true,connected:true})")
                assert await page.locator('[data-control="stac-open"].active').count() == 1
                assert await page.locator('[data-control="auth-toggle"].open').count() == 1
                bounds = await page.locator('[data-control="stac-open"]').bounding_box()
                center = [bounds["x"] + bounds["width"]/2, bounds["y"] + bounds["height"]/2]
                hit = await page.evaluate("(p)=>window.toolbarHit(p)", center)
                assert hit == "stac-open"
                assert (await page.screenshot(type="png")).startswith(b"\x89PNG")
                assert len(browser.contexts) == 1
            finally:
                await browser.close()

    asyncio.run(scenario())

def test_contextual_chromium_strips_keep_native_secure_actions():
    async def scenario():
        with patch("tui_platform.aws.app.native_backend", return_value="classic"):
            app = PlatformWorkspace()
            async with app.run_test() as pilot:
                app.switch_platform("stac")
                app._open_context_actions()
                await pilot.pause()
                menu = app.query_one(ContextActions)
                strip = menu.query_one("#chromium-context-actions", ChromiumControlStrip)
                assert strip.group == "context_stac"
                assert not strip.display
                assert menu.query_one("#stac-assets", Button).display
                strip._press_native("context-close")
                await pilot.pause()
                assert not app.query(ContextActions)

    asyncio.run(scenario())


def test_chromium_toolbar_never_hides_native_buttons_before_first_frame():
    import inspect
    source = inspect.getsource(ChromiumControlStrip.start)
    capture = inspect.getsource(ChromiumControlStrip.capture)
    assert "self._frame_ready = False" in source
    assert "self._toggle_native(False)" not in source
    assert "self._frame_ready = True" in capture
    assert capture.index("widget.image =") < capture.index("self._toggle_native(False)")
    assert "self._toggle_native(True)" in capture
    assert "stderr:chromium-controls" in capture


def test_kitty_toolbar_bounds_actual_image_cells_at_426_columns():
    """The TGP renderer rejects coordinates outside its diacritic table."""
    from types import SimpleNamespace
    from textual.app import App
    from textual.widgets import Static
    from tui_platform.chromium_controls import kitty_control_cell_limit

    class GuardedImage(Static):
        def __init__(self, _image, **kwargs):
            super().__init__("safe image frame", **kwargs)

        def render_line(self, y):
            limit = kitty_control_cell_limit()
            assert self.size.width <= limit
            assert self.size.height <= limit
            return super().render_line(y)

    class Fixture(App):
        def compose(self):
            yield ChromiumControlStrip(self, group="jira_detail", id="wide-strip")
            yield Button("Save", id="jira-detail-save")
            yield Button("Close", id="jira-detail-close")

    async def scenario():
        with patch("tui_platform.aws.app.native_backend", return_value="kitty"), \
             patch("tui_platform.aws.app.TGPImage", GuardedImage), \
             patch.object(ChromiumControlStrip, "_start_if_visible", lambda self: None):
            app = Fixture()
            async with app.run_test(size=(426, 118)) as pilot:
                strip = app.query_one("#wide-strip", ChromiumControlStrip)
                strip.display = True
                await pilot.pause()
                frame = strip.query_one("#chromium-control-frame")
                limit = kitty_control_cell_limit()
                assert 5 < frame.content_region.width <= limit
                assert strip.size.width == 426
                region = frame.content_region
                near_right = SimpleNamespace(screen_x=region.right-1, screen_y=region.y)
                assert 0 < strip.point(near_right)[0] < strip.viewport[0]
                outside = SimpleNamespace(screen_x=region.right, screen_y=region.y)
                assert strip.point(outside) is None
                await pilot.resize_terminal(160, 50)
                await pilot.pause()
                assert frame.content_region.width <= 160
                await pilot.resize_terminal(426, 118)
                await pilot.pause()
                assert frame.content_region.width <= limit

    asyncio.run(scenario())
