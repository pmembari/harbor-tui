"""Backward-compatible module alias."""
import sys as _sys
from .chromium import theme as _implementation
_sys.modules[__name__] = _implementation
