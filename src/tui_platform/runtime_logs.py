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


def record(source, message):
    if not isinstance(message, str):
        message = str(message)
    clean = _ANSI.sub("", message)
    clean = "".join(c for c in clean if c == "\t" or (c.isprintable() and c not in "\r\n"))
    clean = _SECRET.sub(r"\1[REDACTED]", clean)
    if not clean.strip():
        return
    with _LOCK:
        _EVENTS.append({"time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                        "source": source, "message": clean[:1500]})


def snapshot():
    with _LOCK:
        return list(_EVENTS)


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
