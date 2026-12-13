import json
import pytest
from tui_platform.stac_queries import advanced_parameters


def test_property_filters():
    result = advanced_parameters(cloud="10", platform="sentinel-2a", query='{"sar:instrument_mode":{"eq":"IW"}}', sort="-datetime")
    assert json.loads(result["query"]) == {"eo:cloud_cover":{"lte":10}, "platform":{"eq":"sentinel-2a"}, "sar:instrument_mode":{"eq":"IW"}}
    assert result["sortby"] == "-datetime"


def test_cql2():
    assert advanced_parameters(filter="platform = 'sentinel-2a'")["filter-lang"] == "cql2-text"


@pytest.mark.parametrize("kwargs", [{"cloud":"101"}, {"query":"[]"}, {"query":"bad"}, {"cloud":"10","filter":"x = 1"}])
def test_invalid_filters(kwargs):
    with pytest.raises(ValueError):
        advanced_parameters(**kwargs)


def test_empty():
    assert advanced_parameters() == {}
