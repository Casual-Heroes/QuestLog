"""Compatibility alias for :mod:`app.lfg.lfg_portability_schema`."""

import sys

from app.lfg import lfg_portability_schema as _implementation

sys.modules[__name__] = _implementation
