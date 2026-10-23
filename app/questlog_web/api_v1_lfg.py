"""Compatibility alias for :mod:`app.lfg.api_v1_lfg`."""

import sys

from app.lfg import api_v1_lfg as _implementation

sys.modules[__name__] = _implementation
