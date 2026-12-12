import asyncio
import httpx
from platform_tui.harbor import retry

def test_read_retry(monkeypatch):
    monkeypatch.setattr(retry.time, "sleep", lambda _: None)
    calls = []
    def handler(req):
        calls.append(req)
        return httpx.Response(503 if len(calls) < 3 else 200)
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        assert retry.request(client, "GET", "https://example.org").status_code == 200
    assert len(calls) == 3

def test_no_write_or_auth_retry(monkeypatch):
    for method, status in [("POST", 503), ("DELETE", 503), ("GET", 401), ("GET", 403)]:
        calls = []
        def handler(req):
            calls.append(req)
            return httpx.Response(status)
        with httpx.Client(transport=httpx.MockTransport(handler)) as client:
            assert retry.request(client, method, "https://example.org").status_code == status
        assert len(calls) == 1

def test_async_retry(monkeypatch):
    async def no_sleep(_):
        pass
    monkeypatch.setattr(retry.asyncio, "sleep", no_sleep)
    calls = []
    def handler(req):
        calls.append(req)
        return httpx.Response(429 if len(calls) == 1 else 200)
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            assert (await retry.async_request(client, "GET", "https://example.org")).status_code == 200
    asyncio.run(run())
    assert len(calls) == 2
