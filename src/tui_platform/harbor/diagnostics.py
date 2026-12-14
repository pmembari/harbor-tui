"""Safe, actionable Harbor diagnostics without leaking tokens or response bodies."""
import logging
import httpx

log = logging.getLogger("harbor_tui")
SESSION_HINT = (
    "Open Authentication, verify the registry and credentials, then reconnect."
)


def describe_error(exc):
    if isinstance(exc, (ValueError, TypeError)) and not isinstance(exc, httpx.HTTPError):
        return "Invalid registry configuration. Check the HTTPS URL and authentication fields."
    status = getattr(getattr(exc, "response", None), "status_code", None)
    if status == 400:
        return "Invalid Harbor request (HTTP 400). Review the selected resource and parameters."
    if status == 401:
        return "Harbor authentication failed (HTTP 401). " + SESSION_HINT
    if status == 403:
        return "Harbor access denied (HTTP 403). Check project permissions and your account role."
    if status == 404:
        return "Harbor resource not found (HTTP 404). Refresh and verify the project or repository."
    if status == 408:
        return "Harbor request timed out (HTTP 408). Check connectivity and retry."
    if status == 409:
        return "Harbor resource conflict (HTTP 409). Refresh before repeating this operation."
    if status == 429:
        return "Harbor rate limit reached (HTTP 429). Retry after a short interval."
    if status in (500, 502, 503, 504):
        return f"Harbor server unavailable (HTTP {status}). Try again later."
    if status is not None:
        return f"Harbor request failed (HTTP {status}). Review the operation and retry."
    if isinstance(exc, (TimeoutError, httpx.TimeoutException)):
        return "Harbor connection timed out. Check the registry hostname, network or VPN, and retry."
    if isinstance(exc, httpx.ConnectError):
        return "Cannot connect to Harbor. Check the HTTPS URL, DNS, VPN and TLS certificate."
    if isinstance(exc, (httpx.NetworkError, httpx.RemoteProtocolError)):
        return "Harbor network connection failed. Check connectivity and retry."
    if isinstance(exc, httpx.InvalidURL):
        return "Invalid Harbor URL. Enter an HTTPS registry origin."
    return f"Harbor operation failed ({type(exc).__name__}). Retry or check Information > Logs."


def report_error(exc):
    message = describe_error(exc)
    # Never log request bodies, response bodies, Authorization, or raw exception
    # strings, which may contain secrets or private registry endpoints.
    log.warning("%s", message)
    return message


def empty_projects():
    message = "No visible Harbor projects. Check project permissions or reconnect. " + SESSION_HINT
    log.warning("%s", message)
    return message


def require_connection(harbor):
    """Raise a meaningful, credential-free error instead of an AttributeError."""
    if harbor is None:
        raise RuntimeError("Harbor is not connected. Open Authentication to connect.")
    return harbor
