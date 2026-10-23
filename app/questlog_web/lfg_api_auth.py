"""Compatibility alias for :mod:`app.lfg.lfg_api_auth`."""

import sys

from app.lfg import lfg_api_auth as _implementation

sys.modules[__name__] = _implementation
