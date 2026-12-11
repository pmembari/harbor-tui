"""Safe, actionable diagnostics without credential or response-body logging."""
import logging
import httpx
log = logging.getLogger("harbor_tui")
SESSION_HINT = "Refresh your Harbor browser session (sign out and back in if needed), then reconnect (a) with Docker credentials or your CLI secret."
def describe_error(exc):
    status = getattr(getattr(exc, "response", None), "status_code", None)
    if status == 401:
        return "Authentication rejected (HTTP 401). " + SESSION_HINT
    if status == 403:
        return "Access denied (HTTP 403). Check project permissions."
    if isinstance(exc, (TimeoutError, httpx.TimeoutException)):
        return "Registry request timed out. Check connectivity and retry (r). If your OIDC session expired, " + SESSION_HINT
    return "Operation failed (" + type(exc).__name__ + (f", HTTP {status}" if status else "") + "). Retry or check diagnostics."
def report_error(exc):
    message = describe_error(exc)
    log.warning("%s", message)
    return message
def empty_projects():
    message = "No visible projects; authentication may be expired or unverified. " + SESSION_HINT
    log.warning("%s", message)
    return message
