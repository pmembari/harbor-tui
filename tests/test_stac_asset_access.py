"""No-network regression checks for asset selection, credential scoping and map art."""
from __future__ import annotations

import pytest

from tui_platform.stac_asset_access import (
    explicit_headers, matching_origin, selected_candidates, validate_origin,
)
from tui_platform.stac_nav_graphic import artwork, WIDTH, HEIGHT, hit_test, slider_percent, compose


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
    from PIL import Image
    image = artwork(50, 5)
    assert image.mode == "RGBA"
    assert image.size == (WIDTH, HEIGHT)
    assert image.getpixel((0, 0))[3] == 0
    assert image.getpixel((56, 49))[3] > 0
    assert image.getpixel((56, 106))[3] > 0
    assert hit_test(12+56, 12+27) == "up"
    assert hit_test(12+56, 12+70) == "down"
    assert hit_test(12+34, 12+49) == "left"
    assert hit_test(12+78, 12+49) == "right"
    assert hit_test(12+56, 12+49) == "fit"
    assert hit_test(12+56, 12+106) == "plus"
    assert hit_test(12+56, 12+136) == "minus"
    assert hit_test(12+56, 12+175) == "slider"
    assert hit_test(180, 170) is None
    assert slider_percent(12+160) == 100
    assert slider_percent(12+191) == 1
    base = Image.new("RGB", (480, 360), "white")
    base.info["camera_center"] = [-8, 39]
    result = compose(base, 50)
    assert result.info["camera_center"] == [-8, 39]
    assert result.getpixel((400, 250)) == base.getpixel((400, 250))


def test_exact_asset_key_rejects_missing_band_without_network():
    pytest.importorskip("rasterio")
    from tui_platform.stac_preview_layer import prepare_layer
    assert prepare_layer(ITEM, BASE, asset_key="does-not-exist") is None
    with pytest.raises(ValueError):
        prepare_layer(ITEM, BASE, asset_key="red", palette="unexpected")
    with pytest.raises(ValueError):
        prepare_layer(ITEM, BASE, asset_key="red", opacity=1.5)
