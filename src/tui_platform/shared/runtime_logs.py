"""Bounded runtime stdout/stderr capture without interfering with terminal rendering.

Only printable text lines are collected. Terminal control sequences are never
captured as logs; original streams receive every byte unchanged.
"""
from __future__ import annotations

from collections import deque
import asyncio
import logging
import re
import sys
import threading
import traceback
from pathlib import Path
from datetime import datetime, timezone

_LOCK = threading.RLock()
_EVENTS = deque(maxlen=500)
_ORIGINAL = {}
_CAPTURE = {}
_MAX_LINE = 4096
_ANSI = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07]*(?:\x07|\x1b\\))")
_SECRET = re.compile(r"(?i)(authorization\s*[:=]\s*(?:bearer|basic)\s+|(?:password|secret|access[_-]?token|api[_-]?key)\s*[:=]\s*)\S+")


_URL = re.compile(r"https?://[^\s<>'\"]+", re.IGNORECASE)
_SENSITIVE = re.compile(
    r"(?i)((?:aws_)?(?:secret_access_key|access_key_id|session_token|"
    r"client_secret|password|secret|access[_-]?token|api[_-]?key|"
    r"x-amz-signature|x-amz-credential|token)"
    r"\s*[:=]\s*[\"]?)[^\s,;&\"]+"
)
_LEVELS = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}


def sanitize(message):
    """Treat all log streams as untrusted, including third-party subprocesses."""
    if not isinstance(message, str):
        message = str(message)
    clean = _ANSI.sub("", message)
    clean = "".join(c for c in clean if c == "\t" or (c.isprintable() and c not in "\r\n"))
    clean = _URL.sub("[URL REDACTED]", clean)
    # Quoted values may contain spaces, including JSON-style keys.
    clean = re.sub(
        r"""(?i)(["']?(?:authorization|password|passwd|secret|aws_secret_access_key|aws_access_key_id|session_token|client_secret|access[_-]?token|api[_-]?key|token)["']?\s*[:=]\s*)(["'])(.*?)\2""",
        r"\1[REDACTED]", clean)
    clean = _SECRET.sub(r"\1[REDACTED]", clean)
    clean = _SENSITIVE.sub(r"\1[REDACTED]", clean)
    clean = re.sub(r"(?i)\b(?:bearer|basic)\s+[A-Za-z0-9._~+/=-]+", "[AUTH REDACTED]", clean)
    clean = re.sub(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b|\b(?:ghp_|github_pat_|sk-)[A-Za-z0-9_-]+", "[KEY REDACTED]", clean)
    return clean[:1500]


def source_group(source):
    """One stable vocabulary across Harbor, S3, STAC and Code Space."""
    value = str(source).lower()
    if "vscode-native" in value or value == "microsoft vs code":
        return "Microsoft VS Code"
    if value in ("stdout", "stderr"):
        return value.capitalize()
    if "code-server" in value or value in ("code", "code space"):
        return "Code Space"
    if value in ("jira", "jiratui"):
        return "Jira"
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
    if re.search(r"\b(error|failed|failure|exception|traceback|denied)\b", message):
        return "ERROR"
    if re.search(r"\b(warn|warning|timeout|timed out)\b", message):
        return "WARNING"
    return "INFO"


def record(source, message, *, level=None):
    clean = sanitize(message)
    if not clean.strip():
        return
    with _LOCK:
        _EVENTS.append({"time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                        "source": sanitize(source)[:80], "level": _level(clean, level),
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
    return "\n".join(
        f"[{event['time']}] [{source_group(event['source'])}] "
        + (f"[{sanitize(event['source'])}] " if event["source"].startswith(("stdout", "stderr", "logging:")) else "")
        + f"{event.get('level', 'INFO')}: {sanitize(event['message'])}"
        for event in events
    )


def clear():
    """Only clear the in-memory ring buffer; never delete diagnostic files."""
    with _LOCK:
        _EVENTS.clear()
        _CAPTURE.clear()


class _Lines:
    """Bounded line assembler; do not export incomplete credential fragments."""
    def __init__(self, source):
        self.source = source
        self.pending = ""
        self.discard = False
        self.private_key = False

    def feed(self, data):
        if not isinstance(data, str) or not data:
            return
        for index, chunk in enumerate(data.split("\n")):
            if index:
                self.finish_line()
            if self.discard:
                continue
            if len(self.pending) + len(chunk) > _MAX_LINE:
                self.pending = ""
                self.discard = True
                continue
            self.pending += chunk

    def finish_line(self):
        line, self.pending = self.pending, ""
        if self.discard:
            self.discard = False
            record(self.source, "[oversized line omitted]")
            return
        if "-----BEGIN " in line and "PRIVATE KEY-----" in line:
            self.private_key = True
            record(self.source, "[private key omitted]")
        if self.private_key:
            if "-----END " in line and "PRIVATE KEY-----" in line:
                self.private_key = False
            return
        # The renderer uses control sequences, not printable logs.
        if "\x1b" in line:
            return
        record(self.source, line)

    def finish(self):
        if self.pending or self.discard:
            self.finish_line()


def capture_print(source, data):
    """Textual sends print/write fragments, including newline-only events."""
    with _LOCK:
        lines = _CAPTURE.setdefault(source, _Lines(source))
        lines.feed(data)


async def capture_pipe(reader, source):
    """Drain a child process pipe incrementally; never persist raw output."""
    import codecs
    decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
    lines = _Lines(source)
    try:
        while chunk := await reader.read(4096):
            lines.feed(decoder.decode(chunk))
        lines.feed(decoder.decode(b"", final=True))
        lines.finish()
    except asyncio.CancelledError:
        raise
    except (OSError, ValueError) as exc:
        record_exception(source, "reading process output", exc)


def record_exception(source, phase, exc):
    """Record a sanitized reason and stack locations, never source text/locals."""
    message = sanitize(str(exc)) or "no additional error message"
    record(source, f"{phase}: {type(exc).__name__}: {message}", level="ERROR")
    for frame in traceback.extract_tb(exc.__traceback__)[-8:]:
        record(source, f"  at {Path(frame.filename).name}:{frame.lineno} in {frame.name}", level="ERROR")
    return message


class _Mirror:
    def __init__(self, stream, source):
        self._stream = stream
        self._source = source
        self._lines = _Lines(source)

    def write(self, data):
        result = self._stream.write(data)
        with _LOCK:
            self._lines.feed(data)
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
            record("logging:" + record_obj.name, record_obj.getMessage(), level=record_obj.levelname)
            if record_obj.exc_info and record_obj.exc_info[1]:
                record_exception("logging:" + record_obj.name, "logged exception", record_obj.exc_info[1])
        except Exception:
            self.handleError(record_obj)


_HANDLER = _LogHandler()
_HANDLER.setFormatter(logging.Formatter("%(levelname)s %(message)s"))


def install(*, mirror_streams=True):
    """Install logging; the Textual app uses Print events instead of mirrors."""
    with _LOCK:
        if _ORIGINAL:
            return
        _ORIGINAL["stdout"] = sys.stdout
        _ORIGINAL["stderr"] = sys.stderr
        if mirror_streams:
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

