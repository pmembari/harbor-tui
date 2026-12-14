"""Bounded runtime stdout/stderr capture without interfering with terminal rendering.

Only printable text lines are collected. Terminal control sequences are never
captured as logs; original streams receive every byte unchanged.
"""
from __future__ import annotations

from collections import deque
import io
import logging
import re
import sys
import threading
from datetime import datetime, timezone

_LOCK = threading.RLock()
_EVENTS = deque(maxlen=500)
_ORIGINAL = {}
_ANSI = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07]*(?:\x07|\x1b\\))")
_SECRET = re.compile(r"(?i)(authorization\s*[:=]\s*(?:bearer|basic)\s+|(?:password|secret|access[_-]?token|api[_-]?key)\s*[:=]\s*)\S+")


_URL = re.compile(r"https?://[^\\s<>'\\\"]+", re.IGNORECASE)
_SENSITIVE = re.compile(
    r"(?i)((?:aws_)?(?:secret_access_key|access_key_id|session_token|"
    r"client_secret|password|secret|access[_-]?token|api[_-]?key|"
    r"authorization|x-amz-signature|x-amz-credential|token)"
    r"\\s*[:=]\\s*[\\\"]?)[^\\s,;&\\\"]+"
)
_LEVELS = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}


def sanitize(message):
    """Treat all log streams as untrusted, including third-party subprocesses."""
    if not isinstance(message, str):
        message = str(message)
    clean = _ANSI.sub("", message)
    clean = "".join(c for c in clean if c == "\\t" or (c.isprintable() and c not in "\\r\\n"))
    clean = _URL.sub("[URL REDACTED]", clean)
    clean = _SENSITIVE.sub(r"\\1[REDACTED]", clean)
    clean = _SECRET.sub(r"\\1[REDACTED]", clean)
    return clean[:1500]


def source_group(source):
    """One stable vocabulary across Harbor, S3, STAC and Code Space."""
    value = str(source).lower()
    if "code-server" in value or value in ("code", "code space"):
        return "Code Space"
    if "harbor" in value:
        return "Harbor"
    if any(part in value for part in ("stac", "pystac", "cwl")):
        return "STAC"
    if any(part in value for part in ("aws", "boto", "s3")):
        return "S3"
    return "Runtime"


def _level(message, level):
    requested = str(level or "").upper()
    if requested in _LEVELS:
        return requested
    if requested in ("FAILED", "DENIED", "ERROR"):
        return "ERROR"
    if requested in ("WARN", "WARNING"):
        return "WARNING"
    message = message.lower()
    if re.search(r"\\b(error|failed|failure|exception|traceback|denied)\\b", message):
        return "ERROR"
    if re.search(r"\\b(warn|warning|timeout|timed out)\\b", message):
        return "WARNING"
    return "INFO"


def record(source, message, *, level=None):
    clean = sanitize(message)
    if not clean.strip():
        return
    with _LOCK:
        _EVENTS.append({"time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                        "source": str(source)[:80], "level": _level(clean, level),
                        "message": clean})


def snapshot(source=None, level=None):
    with _LOCK:
        events = [dict(event) for event in _EVENTS]
    # The export path sanitizes again even for retained/legacy events.
    for event in events:
        event["message"] = sanitize(event.get("message", ""))
    if source and source != "All":
        events = [event for event in events if source_group(event["source"]) == source]
    if level and level != "All":
        events = [event for event in events if event.get("level", "INFO") == level]
    return events


def format_logs(events):
    return "\\n".join(
        f"[{event['time']}] [{source_group(event['source'])}] "
        f"{event.get('level', 'INFO')}: {sanitize(event['message'])}"
        for event in events
    )


def clear():
    """Only clear the in-memory ring buffer; never delete diagnostic files."""
    with _LOCK:
        _EVENTS.clear()


class _Mirror:
    def __init__(self, stream, source):
        self._stream = stream
        self._source = source
        self._pending = ""

    def write(self, data):
        result = self._stream.write(data)
        if isinstance(data, str) and data and "\x1b" not in data:
            # Textual/Rich controls usually include ESC sequences; don't
            # record rendered screen frames as application output.
            self._pending += data
            lines = self._pending.split("\n")
            self._pending = lines.pop()[-1500:]
            for line in lines:
                record(self._source, line)
            if len(self._pending) > 1500:
                record(self._source, self._pending)
                self._pending = ""
        return result

    def flush(self):
        return self._stream.flush()

    def __getattr__(self, name):
        return getattr(self._stream, name)

    def isatty(self):
        return self._stream.isatty()

    def fileno(self):
        return self._stream.fileno()


class _LogHandler(logging.Handler):
    def emit(self, record_obj):
        try:
            record("logging:" + record_obj.name, self.format(record_obj))
        except Exception:
            self.handleError(record_obj)


_HANDLER = _LogHandler()
_HANDLER.setFormatter(logging.Formatter("%(levelname)s %(message)s"))


def install():
    """Capture Python stdout/stderr plus logging while preserving original I/O."""
    with _LOCK:
        if _ORIGINAL:
            return
        _ORIGINAL["stdout"] = sys.stdout
        _ORIGINAL["stderr"] = sys.stderr
        sys.stdout = _Mirror(sys.stdout, "stdout")
        sys.stderr = _Mirror(sys.stderr, "stderr")
        logging.getLogger().addHandler(_HANDLER)


def uninstall():
    with _LOCK:
        if not _ORIGINAL:
            return
        if isinstance(sys.stdout, _Mirror):
            sys.stdout = _ORIGINAL["stdout"]
        if isinstance(sys.stderr, _Mirror):
            sys.stderr = _ORIGINAL["stderr"]
        logging.getLogger().removeHandler(_HANDLER)
        _ORIGINAL.clear()
