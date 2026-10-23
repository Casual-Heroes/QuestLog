"""Compatibility alias for :mod:`app.questlink.service`."""

import sys

from app.questlink import service as _implementation

sys.modules[__name__] = _implementation
