"""Compatibility alias for :mod:`app.lfg.lfg_schema`."""

import sys

from app.lfg import lfg_schema as _implementation

sys.modules[__name__] = _implementation
