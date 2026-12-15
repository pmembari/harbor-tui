"""One clipboard route for the shared information and runtime log viewer.

Prefer the native desktop clipboard where available, then fall back to Textual's
terminal clipboard (OSC 52 / Kitty). The latter cannot confirm delivery.
"""
from __future__ import annotations

from ..harbor.support import native_copy


def copy_text(app, text):
    """Return a verified native provider or 'terminal-unverified'."""
    if not isinstance(text, str):
        text = str(text)
    provider = native_copy(text)
    if provider:
        return provider
    app.copy_to_clipboard(text)
    return "terminal-unverified"
