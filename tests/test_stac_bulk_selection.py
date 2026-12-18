"""Offline regression checks for page-scoped STAC footprint selection."""
from tui_platform.stac_browser import StacBrowser
from tui_platform.stac_graphic import PAGE_HTML


def _browser(count=105):
    browser = StacBrowser()
    browser.document = {"type": "FeatureCollection", "features": []}
    browser.rows = [
        {"kind": "Item" if i != 52 else "Collection",
         "href": f"https://example.org/items/{i}"}
        for i in range(count)
    ]
    return browser


def test_select_page_only_selects_current_visible_items():
    browser = _browser()
    browser.page_index = 0
    browser._select_page_items()
    assert len(browser.selected_items) == 50
    assert "https://example.org/items/0" in browser.selected_items
    assert "https://example.org/items/50" not in browser.selected_items

    browser.page_index = 1
    browser._select_page_items()
    assert len(browser.selected_items) == 49
    assert "https://example.org/items/52" not in browser.selected_items
    assert "https://example.org/items/0" not in browser.selected_items

    browser.page_index = 2
    browser._select_page_items()
    assert len(browser.selected_items) == 5
    assert "https://example.org/items/104" in browser.selected_items


def test_select_page_with_no_items_keeps_selection_empty():
    browser = _browser(0)
    browser.page_index = 0
    browser.selected_items = {"https://example.org/old"}
    browser._select_page_items()
    assert browser.selected_items == set()


def test_chromium_bulk_selection_controls_and_native_hit_test():
    assert 'id="selectAll"' in PAGE_HTML
    assert 'id="clear"' in PAGE_HTML
    assert '"select-all"' in PAGE_HTML
    assert '"deselect-all"' in PAGE_HTML
    assert 'content-visibility:auto' in PAGE_HTML
    assert 'thumbInFlight' in PAGE_HTML
