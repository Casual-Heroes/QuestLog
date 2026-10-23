"""Compatibility alias for :mod:`app.questlink.protocol`."""

import sys

from app.questlink import protocol as _implementation

sys.modules[__name__] = _implementation
