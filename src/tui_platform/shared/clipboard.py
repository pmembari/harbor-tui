"""Shared low-latency, text-only clipboard for the workspace.

Kitty's OSC 52 write updates Textual's local clipboard immediately, without
starting a subprocess or writing a diagnostic file. Reading the desktop
clipboard is optional and happens off the UI thread.
"""
from __future__ import annotations

import asyncio
import os
import shutil
import subprocess

READ_TIMEOUT = 0.20


def copy_text(app, text):
    """Update the local cache and request a terminal clipboard write."""
    app.copy_to_clipboard(str(text))
    return "terminal-unverified"


def _read_commands():
    if os.environ.get("WAYLAND_DISPLAY"):
        yield ("wl-paste", "--no-newline", "--type", "text")
    if os.environ.get("DISPLAY"):
        yield ("xclip", "-selection", "clipboard", "-o")
        yield ("xsel", "--clipboard", "--output")


def read_host_clipboard():
    """Return UTF-8 desktop text, or None when no reader is available.

    An empty clipboard is different from an unavailable clipboard. Never
    log clipboard contents or invoke a shell.
    """
    for command in _read_commands():
        executable = shutil.which(command[0])
        if executable is None:
            continue
        try:
            result = subprocess.run(
                [executable, *command[1:]], stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, timeout=READ_TIMEOUT, check=True,
            )
            return result.stdout.decode("utf-8")
        except (OSError, UnicodeError, subprocess.SubprocessError):
            continue
    return None


async def paste_text(app):
    """Prefer current desktop text; fall back to Textual's session cache."""
    text = await asyncio.to_thread(read_host_clipboard)
    return (app.clipboard or None) if text is None else text
