"""Compatibility alias for :mod:`app.questlink.schema`."""

import sys

from app.questlink import schema as _implementation

sys.modules[__name__] = _implementation
