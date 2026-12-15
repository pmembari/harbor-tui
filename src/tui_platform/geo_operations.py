"""Backward-compatible module alias."""
import sys as _sys
from .geo import operations as _implementation
_sys.modules[__name__] = _implementation
