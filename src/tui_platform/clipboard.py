"""Backward-compatible module alias."""
import sys as _sys
from .shared import clipboard as _implementation
_sys.modules[__name__] = _implementation
