"""Compatibility alias for :mod:`app.questlink.economy`."""

import sys

from app.questlink import economy as _implementation

sys.modules[__name__] = _implementation
