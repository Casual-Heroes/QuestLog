"""Compatibility alias for :mod:`app.journeys.state`."""

import sys

from app.journeys import state as _implementation

sys.modules[__name__] = _implementation
