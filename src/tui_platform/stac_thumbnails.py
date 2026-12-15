"""Backward-compatible module alias."""
import sys as _sys
from .stac import thumbnails as _implementation
_sys.modules[__name__] = _implementation
