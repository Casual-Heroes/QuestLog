"""Compatibility alias for :mod:`app.lfg.lfg_service`."""

import sys

from app.lfg import lfg_service as _implementation

sys.modules[__name__] = _implementation
