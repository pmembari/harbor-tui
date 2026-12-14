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
