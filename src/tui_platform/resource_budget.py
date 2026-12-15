"""Backward-compatible module alias."""
import sys as _sys
from .shared import resource_budget as _implementation
_sys.modules[__name__] = _implementation
