"""Backward-compatible module alias."""
import sys as _sys
from .desktop import shortcut_settings as _implementation
_sys.modules[__name__] = _implementation
