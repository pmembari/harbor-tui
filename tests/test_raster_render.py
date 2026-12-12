"""GeoKit-derived raster color and stretch rules, independent of S3 credentials."""
import pytest

np = pytest.importorskip("numpy")

from platform_tui.aws.raster_render import COLORMAPS, display_range, render, rgb


def test_geokit_colormaps_ported():
    assert set(COLORMAPS) == {"viridis", "plasma", "inferno", "magma", "grayscale", "jet", "terrain", "coolwarm"}
    assert rgb(0, 0, 1, "viridis") == (68, 1, 84)
    assert rgb(1, 0, 1, "viridis") == (253, 231, 37)


def test_percentiles_exclude_nodata():
    arr = np.ma.array([[0, 1], [2, 1_000_000]], mask=[[True, False], [False, True]])
    (lo, hi), extremes, count = display_range(arr, 0)
    assert (lo, hi) == (1, 2)
    assert extremes == (1, 2)
    assert count == 2


def test_render_masks_nodata_and_has_legend():
    pixels = np.ma.array([[0., 1.], [2., 3.]], mask=[[True, False], [False, False]])
    image, legend, stats = render(pixels, "plasma", 2)
    assert "▀" in image.plain
    assert "Plasma" in legend.plain
    assert stats["valid"] == 3
    assert stats["coverage"] == 75.0


def test_flat_values_do_not_divide_by_zero():
    pixels = np.full((2, 3), 5., dtype="float64")
    _, _, stats = render(pixels, "grayscale", 2)
    assert stats["min"] == stats["max"] == 5.
    assert stats["display_max"] > stats["display_min"]
