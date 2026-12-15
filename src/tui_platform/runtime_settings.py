"""Backward-compatible module alias."""
import sys as _sys
from .code import runtime_settings as _implementation
_sys.modules[__name__] = _implementation
