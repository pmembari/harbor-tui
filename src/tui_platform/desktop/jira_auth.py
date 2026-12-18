"""Session-only Jira Server/Data Center username and password authentication."""
from __future__ import annotations

import asyncio
import json
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import httpx


@dataclass(frozen=True)
class JiraCredentials:
    base_url: str
    username: str
    password: str = field(repr=False)

    @classmethod
    def from_fields(cls, url: str, username: str, password: str):
        try:
            parts = urlsplit(url.strip())
            if (parts.scheme.lower() != "https" or not parts.hostname
                    or parts.username is not None or parts.password is not None
                    or parts.query or parts.fragment or any(c.isspace() for c in parts.netloc)
                    or "\\" in parts.netloc):
                raise ValueError
            # Accessing port also rejects malformed port numbers.
            _ = parts.port
        except ValueError:
            raise ValueError("Enter a valid HTTPS Jira server URL, without credentials or a query.") from None
        path = parts.path.rstrip("/")
        if path.endswith("/login.jsp"):
            path = path[:-len("/login.jsp")]
        if "/rest/api/" in path or path.endswith(".jsp"):
            raise ValueError("Enter the Jira server root or its login.jsp URL.")
        username = username.strip()
        if not username or not password or ":" in username:
            raise ValueError("Enter your Jira username and password.")
        return cls(urlunsplit(("https", parts.netloc, path, "", "")), username, password)


@dataclass(frozen=True)
class ConnectionResult:
    ok: bool
    message: str


async def test_connection(credentials: JiraCredentials, *, transport=None) -> ConnectionResult:
    """Verify a read-only identity endpoint, without following authentication redirects."""
    async def request():
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(12, connect=5), follow_redirects=False,
            transport=transport,
        ) as client:
            async with client.stream(
                "GET", credentials.base_url + "/rest/api/2/myself",
                auth=httpx.BasicAuth(credentials.username, credentials.password),
                headers={"Accept": "application/json"},
            ) as response:
                code = response.status_code
                if code == 401:
                    return ConnectionResult(False, "401: credentials rejected or Basic Authentication disabled.")
                if code == 403:
                    return ConnectionResult(False, "403: Jira denied access. Check permissions or VPN policy.")
                if 300 <= code < 400:
                    return ConnectionResult(False, "Jira redirected the API request. Browser/SSO login may be required.")
                if code != 200:
                    return ConnectionResult(False, f"Jira API returned HTTP {code}. Check the server URL.")
                if "json" not in response.headers.get("content-type", "").lower():
                    return ConnectionResult(False, "Jira returned a web page instead of API identity JSON.")
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    body.extend(chunk)
                    if len(body) > 65536:
                        return ConnectionResult(False, "Unexpectedly large Jira identity response.")
                try:
                    identity = json.loads(body)
                except (ValueError, UnicodeError):
                    identity = None
                if not isinstance(identity, dict) or not any(identity.get(k) for k in ("name", "key", "accountId")):
                    return ConnectionResult(False, "Jira did not return an authenticated user identity.")
                return ConnectionResult(True, "Jira API authentication successful.")

    try:
        return await asyncio.wait_for(request(), timeout=15)
    except (asyncio.TimeoutError, httpx.TimeoutException):
        return ConnectionResult(False, "Connection timed out. Check NetBird/VPN and Jira availability.")
    except httpx.ConnectError:
        return ConnectionResult(False, "Cannot connect to Jira. Check VPN, DNS and TLS certificates.")
    except (httpx.HTTPError, ValueError):
        return ConnectionResult(False, "Jira connection failed. Check the URL and network configuration.")


class SessionConfig:
    """JiraTUI requires an existing YAML file; keep its actual secrets in the child environment.

    Upstream gives YAML settings priority over environment variables. A private,
    secret-free file ensures a previously saved profile cannot override this login.
    """
    def __init__(self):
        self._directory = tempfile.TemporaryDirectory(prefix="tui-jira-auth-")
        self.path = Path(self._directory.name) / "config.yaml"
        self.path.write_text(
            "cloud: false\njira_api_version: 2\nuse_bearer_authentication: false\n"
            "use_cert_authentication: false\nenable_logging: false\nssl: null\n",
            encoding="utf-8",
        )
        self.path.chmod(0o600)

    def environment(self, credentials: JiraCredentials):
        return {
            "JIRA_TUI_CONFIG_FILE": str(self.path),
            "JIRA_API_BASE_URL": credentials.base_url,
            "JIRA_BASE_URL": credentials.base_url,
            "JIRA_API_USERNAME": credentials.username,
            "JIRA_API_TOKEN": credentials.password,
        }

    def close(self):
        self._directory.cleanup()
