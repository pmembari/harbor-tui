import asyncio

from tui_platform.stac_auth import StacAuth, load_profile, save_profile


def test_profile_roundtrip(tmp_path, monkeypatch):
    path = tmp_path / "credentials"
    monkeypatch.setenv("STAC_AUTH_PATH", str(path))
    values = {"IAM_PASSWORD": "test%password", "STAC_ENDPOINT_MAIN": "https://example.org"}
    save_profile("demo", values)
    assert load_profile("demo")["IAM_PASSWORD"] == "test%password"
    assert load_profile("demo")["STAC_ENDPOINT_MAIN"] == "https://example.org"
    assert path.stat().st_mode & 0o777 == 0o600
    assert (tmp_path / "config").stat().st_mode & 0o777 == 0o600


def test_bearer_origin_scope():
    auth = StacAuth({"STAC_ENDPOINT_MAIN": "https://example.org/stac",
                     "STAC_BEARER_TOKEN": "test-token"})
    assert asyncio.run(auth.headers("https://example.org/items")) == {"Authorization": "Bearer test-token"}
    assert asyncio.run(auth.headers("https://other.example/items")) == {}
    assert asyncio.run(auth.headers("http://example.org/items")) == {}
