"""No-network regression checks for asset selection, credential scoping and map art."""
from __future__ import annotations

import pytest

from tui_platform.stac_asset_access import (
    explicit_headers, matching_origin, selected_candidates, validate_origin,
)
from tui_platform.stac_nav_graphic import artwork, WIDTH, HEIGHT


ITEM = {
    "type": "Feature",
    "assets": {
        "thumbnail": {"href": "https://media.example.org/quicklook.png",
                      "type": "image/png", "roles": ["thumbnail"]},
        "overview": {"href": "https://media.example.org/overview.jpg",
                     "type": "image/jpeg", "roles": ["overview"]},
        "red": {"href": "https://media.example.org/r.tif", "type": "image/tiff"},
        "green": {"href": "https://media.example.org/g.tif", "type": "image/tiff"},
        "blue": {"href": "https://media.example.org/b.tif", "type": "image/tiff"},
    },
    "properties": {"renders": {"true_color": {"assets": ["red", "green", "blue"],
                                            "rescale": [[0, 10000]] * 3}}},
}
BASE = "https://catalog.example.org/items/a"


def test_preview_sources_are_explicit():
    assert selected_candidates(ITEM, BASE, "thumbnail")[0]["kind"] == "image"
    assert selected_candidates(ITEM, BASE, "overview")[0]["kind"] == "image"
    renders = selected_candidates(ITEM, BASE, "renders")
    assert len(renders) == 1
    assert [a[0] for a in renders[0]["assets"]] == ["red", "green", "blue"]
    assert selected_candidates(ITEM, BASE, "rgb")
    assert selected_candidates(ITEM, BASE, "cog")
    with pytest.raises(ValueError):
        selected_candidates(ITEM, BASE, "unexpected")


def test_preview_link_relation():
    item = {"assets": {}, "links": [
        {"rel": "overview", "href": "https://media.example.org/view.jpg", "type": "image/jpeg"}]}
    assert len(selected_candidates(item, BASE, "overview")) == 1


@pytest.mark.parametrize("value", [
    "http://media.example.org", "https://media.example.org/path",
    "https://user:password@media.example.org", "https://127.0.0.1",
    "https://media.example.org?token=abc", "file:///tmp/secret",
])
def test_bad_auth_origins_rejected(value):
    with pytest.raises(ValueError):
        validate_origin(value)


def test_credentials_never_cross_origin():
    config = {"auth": "bearer", "origin": validate_origin("https://media.example.org")}
    secrets = {"token": "private-token"}
    assert explicit_headers("https://media.example.org/path.tif", config, secrets) == {
        "Authorization": "Bearer private-token"}
    for url in ("http://media.example.org/path.tif",
                "https://evil.media.example.org/path.tif",
                "https://media.example.org.evil.test/path.tif",
                "https://media.example.org:8443/path.tif"):
        assert not matching_origin(url, config["origin"])
        assert explicit_headers(url, config, secrets) == {}


def test_graphical_navigation_is_transparent_between_buttons():
    canvas = artwork(50, 5)
    assert canvas.mode == "RGBA"
    assert canvas.size == (WIDTH, HEIGHT)
    assert canvas.getpixel((0, 0))[3] == 0
    assert canvas.getpixel((108, 65))[3] > 0
    assert canvas.getpixel((62, 110))[3] > 0
