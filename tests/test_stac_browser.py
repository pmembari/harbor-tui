"""Offline tests for the lightweight STAC document browser."""
import asyncio

import pytest

from tui_platform.stac_browser import (
    StacBrowser, asset_href, catalog_rows, resolve_href, summary,
)


def test_relative_catalog_links_and_api_collection_listing():
    root = "https://example.org/stac/catalog.json"
    assert resolve_href(root, "./items/a.json") == "https://example.org/stac/items/a.json"
    doc = {"type": "Catalog", "links": [
        {"rel": "child", "href": "child.json", "title": "My collection"},
        {"rel": "search", "href": "https://example.org/search", "method": "POST"},
        {"rel": "parent", "href": "../catalog.json"},
    ]}
    rows = catalog_rows(doc, root)
    assert len(rows) == 1
    assert rows[0]["kind"] == "Catalog"
    assert rows[0]["href"] == "https://example.org/stac/child.json"

    listing = {"collections": [{"id": "test", "title": "Test collection"}]}
    rows = catalog_rows(listing, "https://example.org/stac/collections")
    assert rows[0]["href"] == "https://example.org/stac/collections/test"


def test_feature_collection_and_read_only_assets():
    url = "https://example.org/collections/demo/items"
    listing = {"type": "FeatureCollection", "features": [
        {"type": "Feature", "id": "scene-1", "links": [
            {"rel": "self", "href": "https://example.org/items/scene-1"}]}
    ], "links": [{"rel": "next", "href": "?page=2"}]}
    rows = catalog_rows(listing, url)
    assert [row["kind"] for row in rows] == ["Item", "Next page"]
    assert rows[1]["href"] == "https://example.org/collections/demo/items?page=2"

    item = {"type": "Feature", "id": "scene-1", "properties": {"datetime": "2025-01-02T00:00:00Z"},
            "assets": {"thumbnail": {"href": "./thumbnail.png", "title": "Preview image"}}}
    rows = catalog_rows(item, "https://example.org/items/scene-1")
    assert len(rows) == 1
    assert rows[0]["kind"] == "Asset"
    assert rows[0]["navigate"] is False
    assert rows[0]["href"] == "https://example.org/items/thumbnail.png"
    assert "2025-01-02" in summary(item)
    assert asset_href(url, "s3://example-bucket/path.tif") == "s3://example-bucket/path.tif"
    assert asset_href(url, "gs://bucket/item.tif") == "gs://bucket/item.tif"


@pytest.mark.parametrize("href", [
    "file:///etc/passwd", "javascript:alert(1)", "https://user:secret@example.com/data",
    "", "/relative/without/base",
])
def test_reject_unsupported_fetch_urls(href):
    if href == "/relative/without/base":
        with pytest.raises(ValueError):
            resolve_href("", href)
    else:
        with pytest.raises(ValueError):
            resolve_href("https://example.org/catalog.json", href)


def test_stac_pane_renders_without_network():
    from textual.widgets import DataTable, Input
    from tui_platform.workspace import PlatformWorkspace

    async def scenario():
        app = PlatformWorkspace()
        async with app.run_test() as pilot:
            await pilot.click("#stac-open")
            await pilot.pause()
            assert app.query_one(StacBrowser).display
            assert app.query_one(StacBrowser).query_one("#stac-table", DataTable).row_count == 0
            assert app.query_one(StacBrowser).query_one("#stac-url", Input).value.startswith("https://")
            await pilot.click("#stac-close")
            await pilot.pause()
            assert not app.query_one(StacBrowser).display
    asyncio.run(scenario())


def test_catalog_feature_can_open_inline_without_http():
    from types import SimpleNamespace
    from textual.widgets import DataTable
    from tui_platform.workspace import PlatformWorkspace

    async def scenario():
        app = PlatformWorkspace()
        async with app.run_test() as pilot:
            await pilot.click("#stac-open")
            await pilot.pause()
            screen = app.query_one(StacBrowser)
            doc = {"type": "FeatureCollection", "features": [
                {"type": "Feature", "id": "test-item",
                 "assets": {"data": {"href": "https://example.org/data.tif"}}}
            ]}
            screen._show("https://example.org/collections/example/items", doc)
            table = screen.query_one("#stac-table", DataTable)
            screen.on_data_table_row_selected(SimpleNamespace(
                data_table=table, row_key=SimpleNamespace(value="0")))
            assert screen.document["id"] == "test-item"
            assert screen.rows[0]["kind"] == "Asset"
            screen.action_back()
            assert screen.document["type"] == "FeatureCollection"
    asyncio.run(scenario())
