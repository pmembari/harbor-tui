import pytest

from platform_tui.aws.preview import sampled_histogram, histogram_text


def test_histogram_counts_and_mask():
    np = pytest.importorskip("numpy")
    values = np.ma.array([0, 0, 1, 2, 255, np.nan], mask=[0,0,0,0,1,0])
    h = sampled_histogram(values, bins=2)
    assert h["counts"] == [2, 2]
    assert h["edges"] == [0, 1, 2]
    assert "n=4" in histogram_text(h, {})


def test_histogram_empty_and_skewed():
    np = pytest.importorskip("numpy")
    assert histogram_text(sampled_histogram([np.nan]), {}) == "No valid pixels"
    h = sampled_histogram([0]*10000 + [1], bins=32)
    assert sum(h["counts"]) == 10001
    assert "Log (1 + count)" in histogram_text(h, {})
    assert h["counts"][-1] == 1
