"""Local STAC profiles; secrets never enter command arguments or logs."""
import configparser
import os
import tempfile
import time
from pathlib import Path
from urllib.parse import urlsplit

import httpx

CONFIG_KEYS = ("STAC_ENDPOINT_MAIN", "STAC_ENDPOINT_RESULTS", "IAM_URL", "IAM_CLIENT_ID")
SECRET_KEYS = ("IAM_USERNAME", "IAM_PASSWORD", "IAM_CLIENT_SECRET", "STAC_BEARER_TOKEN")
KEYS = CONFIG_KEYS + SECRET_KEYS


def paths():
    credentials = Path(os.environ.get("STAC_AUTH_PATH", "~/.stac/credentials")).expanduser()
    return credentials, credentials.with_name("config")


def read_file(path):
    parser = configparser.ConfigParser(interpolation=None)
    parser.optionxform = str
    if path.exists():
        if path.stat().st_mode & 0o077:
            raise ValueError("STAC profile files must have mode 0600")
        parser.read(path, encoding="utf-8")
    return parser


def load_profile(name):
    result = {}
    for path in reversed(paths()):
        parser = read_file(path)
        if parser.has_section(name):
            result.update(parser[name])
    return {key: result.get(key, "") for key in KEYS}


def save_profile(name, values):
    if not name or any(c in name for c in "[]\r\n") or name == "DEFAULT":
        raise ValueError("Invalid profile name")
    for path, keys in zip(paths(), (SECRET_KEYS, CONFIG_KEYS)):
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        parser = read_file(path)
        parser[name] = {key: values.get(key, "") for key in keys}
        fd, tmp = tempfile.mkstemp(dir=path.parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                parser.write(stream)
            os.replace(tmp, path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)


def origin(url):
    p = urlsplit(url)
    if p.scheme != "https" or not p.hostname or p.username or p.password:
        raise ValueError("Authentication requires HTTPS without URL credentials")
    return (p.scheme, p.hostname, p.port or 443)


class StacAuth:
    def __init__(self, values):
        self.values = dict(values)
        self.token = ""
        self.expires = 0
        self.origins = {origin(values[k]) for k in ("STAC_ENDPOINT_MAIN", "STAC_ENDPOINT_RESULTS") if values.get(k)}
        if not self.origins:
            raise ValueError("Configure a trusted STAC endpoint")
        if not values.get("STAC_BEARER_TOKEN"):
            origin(values.get("IAM_URL", ""))
            if not all(values.get(k) for k in ("IAM_CLIENT_ID", "IAM_USERNAME", "IAM_PASSWORD")):
                raise ValueError("IAM client ID, username and password are required")

    async def headers(self, url):
        try:
            trusted = origin(url) in self.origins
        except ValueError:
            trusted = False
        if not trusted:
            return {}
        if self.values.get("STAC_BEARER_TOKEN"):
            return {"Authorization": "Bearer " + self.values["STAC_BEARER_TOKEN"]}
        if not self.token or time.monotonic() >= self.expires:
            data = {"grant_type": "password"}
            for key in ("CLIENT_ID", "USERNAME", "PASSWORD", "CLIENT_SECRET"):
                data[key.lower()] = self.values.get("IAM_" + key, "")
            try:
                async with httpx.AsyncClient(timeout=12, follow_redirects=False) as client:
                    response = await client.post(self.values["IAM_URL"], data=data)
                    response.raise_for_status()
                    payload = response.json()
                    token = payload["access_token"]
                    if not isinstance(token, str) or not token or "\r" in token or "\n" in token:
                        raise ValueError()
                    self.token = token
                    self.expires = time.monotonic() + max(0, min(3600, int(payload.get("expires_in", 60))) - 15)
            except Exception:
                raise ValueError("IAM token request failed; check profile credentials and endpoint") from None
        return {"Authorization": "Bearer " + self.token}
