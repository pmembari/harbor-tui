"""Smoke tests for the graphical STAC inspector without a Chromium dependency."""

from tui_platform.stac_browser import StacBrowser, catalog_rows
from tui_platform.stac_graphic import PAGE_HTML


def test_graphic_payload_uses_real_stac_item_and_selection():
    browser = StacBrowser()
    item = {
        "type": "Feature",
        "id": "test-item",
        "collection": "test-collection",
        "properties": {"datetime": "2026-01-01T00:00:00Z", "eo:cloud_cover": 8},
        "assets": {
            "thumbnail": {
                "roles": ["thumbnail"],
                "type": "image/jpeg",
                "href": "https://example.com/preview.jpg",
            }
        },
        "geometry": None,
        "links": [],
    }
    browser.current_url = "https://example.com/collections/test-collection/items"
    browser.document = {"type": "FeatureCollection", "features": [item], "links": []}
    browser.rows = catalog_rows(browser.document, browser.current_url)
    browser.selected_items.add(browser.rows[0]["href"])
    payload = browser.graphic_payload()
    assert payload["page"] == 1
    assert payload["items"][0]["id"] == "test-item"
    assert payload["items"][0]["details"]["assets"]["thumbnail"]["roles"] == ["thumbnail"]
    assert payload["checked"] == [browser.rows[0]["href"]]
    assert payload["selected"] == 0


def test_graphic_template_has_interactive_controls_and_no_external_ui_framework():
    for control in ('id="items"', 'id="inspector"', 'id="pager"',
                    'id="jump"', 'id="filter"', 'id="cloud"', 'id="clear"'):
        assert control in PAGE_HTML
    assert "window.stacAction" in PAGE_HTML
    assert "window.stacSet" in PAGE_HTML
    assert "<script src=" not in PAGE_HTML


def test_catalog_links_have_meaningful_names():
    doc = {
        "type": "Catalog",
        "links": [
            {"rel": "child", "href": "collections/sentinel-2-l2a"},
            {"rel": "data", "href": "collections"},
        ],
    }
    rows = catalog_rows(doc, "https://example.com/v1/")
    assert [row["title"] for row in rows] == ["sentinel-2-l2a", "collections"]
    assert rows[0]["kind"] == "Catalog"


def test_real_chromium_clicks_and_incremental_updates():
    """Exercise the actual inline HTML and its native-bridge hit test."""
    import asyncio
    import pytest
    playwright = pytest.importorskip("playwright.async_api")

    async def scenario():
        async with playwright.async_playwright() as engine:
            browser = await engine.chromium.launch(headless=True)
            try:
                page = await browser.new_page(viewport={"width": 900, "height": 720})
                actions = []

                async def action_callback(source, payload):
                    actions.append(payload)

                thumbnail_calls = []
                async def thumbnail_callback(source, payload):
                    import base64
                    import io
                    from PIL import Image
                    thumbnail_calls.append(payload)
                    buffer = io.BytesIO()
                    Image.new("RGB", (4, 4), (0, 100, 50)).save(buffer, "PNG")
                    return "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode()

                await page.expose_binding("stacAction", action_callback)
                await page.expose_binding("stacThumbnail", thumbnail_callback)
                await page.set_content(PAGE_HTML)
                root = {
                    "page": 1, "pages": 1, "more": False,
                    "title": "Earth Search", "subtitle": "STAC catalog",
                    "selected": 0, "checked": [],
                    "items": [
                        {"index": 0, "id": "sentinel-2-l2a", "kind": "Catalog",
                         "href": "https://example.com/collections/sentinel-2-l2a",
                         "details": {"rel": "child", "title": "Sentinel-2 L2A"}},
                    ],
                }
                await page.evaluate("(state) => window.stacSet(state)", root)
                first = page.locator(".item").first
                bounds = await first.bounding_box()
                assert bounds is not None
                hit = await page.evaluate(
                    "(xy) => window.stacHit(xy)",
                    [bounds["x"] + bounds["width"]/2, bounds["y"] + bounds["height"]/2],
                )
                assert hit == {"type": "navigate", "index": 0}
                await first.click()
                assert actions[-1] == {"type": "navigate", "index": 0}
                assert await page.locator(".detail-id").inner_text() == "sentinel-2-l2a"
                assert await page.locator("summary").first.inner_text() == "Catalog / collection"

                item = {
                    "type": "Feature", "id": "S2B_T31TEE", "collection": "sentinel-2-l2a",
                    "properties": {"platform": "sentinel-2b", "eo:cloud_cover": 14},
                    "assets": {"thumbnail": {"href": "https://example.com/preview.jpg"}},
                }
                state = {
                    **root, "selected": 1, "pages": 2, "more": True,
                    "items": [
                        {"index": 0, "id": "S2B_T31TEE", "kind": "Item",
                         "href": "https://example.com/items/1",
                         "details": item, "thumbnail": None},
                        {"index": 1, "id": "S2B_T31TDE", "kind": "Item",
                         "href": "https://example.com/items/2",
                         "details": {"collection": "sentinel-2-l2a",
                                     "properties": {"eo:cloud_cover": 62}},
                         "thumbnail": None},
                    ],
                }
                await page.evaluate("(payload) => window.stacSet(payload)", state)
                # The inspector must expose a per-asset action, not silently
                # select the first compatible image in the STAC item.
                item["assets"]["red"] = {
                    "href": "https://example.com/B04.tif", "type": "image/tiff"}
                enriched = {**state, "selected": 0}
                enriched["items"] = [
                    {**state["items"][0], "details": item},
                    state["items"][1],
                ]
                await page.evaluate("(payload) => window.stacSet(payload)", enriched)
                red = page.locator(".asset-entry").filter(has_text="red").first
                await red.locator("summary").click()
                render_button = red.locator('button[data-stac-action="asset-layer"]')
                rect = await render_button.bounding_box()
                assert rect is not None
                hit = await page.evaluate(
                    "(xy) => window.stacHit(xy)",
                    [rect["x"] + rect["width"]/2,
                     rect["y"] + rect["height"]/2],
                )
                assert hit == {"type": "asset-layer", "index": 0,
                               "asset": "red", "palette": "gray", "opacity": .8}
                await render_button.click()
                assert actions[-1] == hit
                await page.evaluate(
                    "(payload) => window.stacSet(payload)", state)
                await page.wait_for_function(
                    "document.querySelector('.thumb img') && document.querySelector('.thumb img').complete")
                assert thumbnail_calls and thumbnail_calls[0]["index"] in (0, 1)
                first_checkbox = page.locator('.item input[type="checkbox"]').first
                rect = await first_checkbox.bounding_box()
                hit = await page.evaluate(
                    "(xy) => window.stacHit(xy)",
                    [rect["x"] + rect["width"]/2, rect["y"] + rect["height"]/2],
                )
                assert hit == {"type": "toggle", "index": 0}
                await first_checkbox.click()
                assert actions[-1] == {"type": "toggle", "index": 0}
                await page.evaluate("window.__originalItemRow = document.querySelector('.item')")
                await page.evaluate(
                    "(payload) => window.stacSet(payload)",
                    {**state, "checked": ["https://example.com/items/1"]},
                )
                assert await page.evaluate(
                    "document.querySelector('.item') === window.__originalItemRow")
                assert await first_checkbox.is_checked()

                await page.locator("#filter").fill("T31TEE")
                assert await page.locator(".item:visible").count() == 1
                await page.locator("#filter").fill("")
                await page.locator("#filterButton").click()
                await page.locator("#cloud").fill("30")
                assert await page.locator(".item:visible").count() == 1
                await page.locator("#cloud").fill("")
                await page.locator("#go").click()
                assert actions[-1]["type"] == "page"
                assert actions[-1]["page"] == 1
                await page.locator("#jump").fill("2")
                rect = await page.locator("#go").bounding_box()
                hit = await page.evaluate(
                    "(xy) => window.stacHit(xy)",
                    [rect["x"] + rect["width"]/2, rect["y"] + rect["height"]/2],
                )
                assert hit == {"type": "page", "page": 2}
                await page.locator("#open").click()
                assert actions[-1]["type"] == "open"
                await page.locator("#back").click()
                assert actions[-1]["type"] == "back"

                # A published batch reports the full cache rather than just the
                # 50 displayed rows. Revisiting an inspected item reuses its DOM.
                cached = {**enriched, "batchRevision": 3, "loaded": 1000,
                          "pages": 20, "selected": 0, "previews": False}
                await page.evaluate("(payload) => window.stacSet(payload)", cached)
                assert "1000 cached" in await page.locator("#range").inner_text()
                await page.evaluate("window.__cachedTree=document.querySelector('.inspector-body')")
                await page.evaluate("(f)=>window.stacFocus(f)", {
                    "revision":3,"index":1,"details":state["items"][1]["details"]})
                await page.evaluate("(f)=>window.stacFocus(f)", {
                    "revision":3,"index":0,"details":item})
                assert await page.evaluate("window.__cachedTree===document.querySelector('.inspector-body')")
                assert await page.locator("#loadMore").inner_text()=="Load next 1000"
                await page.locator("#loadMore").click()
                assert actions[-1]["type"]=="load-more"

            finally:
                await browser.close()

    asyncio.run(scenario())
