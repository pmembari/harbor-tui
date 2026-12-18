"""Regression checks for the STAC catalog extraction and legacy API."""
import asyncio

from tui_platform import stac_browser
from tui_platform.stac import catalog


def test_legacy_catalog_api_preserves_callable_identity():
    for name in (
        "display_page_size", "resolve_href", "fetch_stac", "fetch_batch",
        "_fetch_batch", "_self_url", "asset_href", "next_batch_url",
        "catalog_rows", "summary",
    ):
        assert getattr(stac_browser, name) is getattr(catalog, name)


def test_catalog_rows_and_pagination_are_preserved():
    base = "https://example.test/collections"
    document = {
        "collections": [{"id": "test", "title": "Test"}],
        "links": [{"rel": "next", "href": "?page=2"}],
    }
    rows = catalog.catalog_rows(document, base)
    assert len(rows) == 1
    assert rows[0]["kind"] == "Collection"
    assert rows[0]["title"] == "Test"
    assert catalog.display_page_size(document) == 10
    assert catalog.next_batch_url(document, base) == base + "?page=2"


def test_catalog_rejects_untrusted_link_schemes():
    for address in ("file:///tmp/secret", "javascript:alert(1)",
                    "https://user:pass@example.test/private"):
        try:
            catalog.resolve_href("https://example.test/", address)
        except ValueError:
            pass
        else:
            raise AssertionError("Unsafe STAC link was accepted")


def test_bounded_fetch_does_not_follow_post_redirects():
    class Response:
        status_code = 307
        headers = {"location": "https://example.test/other"}

    class Stream:
        async def __aenter__(self):
            return Response()

        async def __aexit__(self, *args):
            return None

    class Client:
        def stream(self, *args, **kwargs):
            return Stream()

    async def run():
        await catalog.fetch_stac(
            "https://example.test/search", client=Client(),
            method="POST", json_body={"limit": 1},
        )

    try:
        asyncio.run(run())
    except ValueError as exc:
        assert "POST STAC redirects" in str(exc)
    else:
        raise AssertionError("POST redirect must not be followed")
