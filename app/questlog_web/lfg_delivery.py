"""Compatibility alias for :mod:`app.lfg.lfg_delivery`."""

import sys

from app.lfg import lfg_delivery as _implementation

sys.modules[__name__] = _implementation
