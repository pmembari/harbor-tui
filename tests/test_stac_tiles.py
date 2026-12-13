import pytest
from tui_platform.stac_tiles import mercator, inverse

@pytest.mark.parametrize("lon,lat", [(-55,5),(125,5),(0,0),(12.5,41.9),(-179,70)])
def test_mercator_roundtrip(lon,lat):
    assert inverse(*mercator(lon,lat)) == pytest.approx([lon,lat])
