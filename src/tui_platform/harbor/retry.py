"""Retry only safe registry reads; never replay mutations."""
import asyncio
import logging
import time
import httpx

log = logging.getLogger("harbor_tui.retry")
RETRY_STATUS = {408, 429, 500, 502, 503, 504}
TRANSIENT = (httpx.TimeoutException, httpx.NetworkError, httpx.RemoteProtocolError)

def delay(response, attempt):
    value = response.headers.get("Retry-After", "") if response is not None else ""
    return min(30, max(0, int(value))) if value.isascii() and value.isdigit() and len(value) < 9 else 2 ** attempt

def request(client, method, path, **kwargs):
    attempts = 3 if method.upper() == "GET" else 1
    for attempt in range(attempts):
        response = None
        try:
            response = client.request(method, path, **kwargs)
            if response.status_code not in RETRY_STATUS or attempt == attempts - 1:
                return response
        except TRANSIENT:
            if attempt == attempts - 1:
                raise
        log.warning("Registry read retry %d/%d", attempt + 1, attempts - 1)
        time.sleep(delay(response, attempt))

async def async_request(client, method, path, **kwargs):
    attempts = 3 if method.upper() == "GET" else 1
    for attempt in range(attempts):
        response = None
        try:
            response = await client.request(method, path, **kwargs)
            if response.status_code not in RETRY_STATUS or attempt == attempts - 1:
                return response
        except TRANSIENT:
            if attempt == attempts - 1:
                raise
        log.warning("Registry read retry %d/%d", attempt + 1, attempts - 1)
        await asyncio.sleep(delay(response, attempt))
