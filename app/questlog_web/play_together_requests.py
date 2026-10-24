"""Compatibility alias for :mod:`app.lfg.play_together_requests`."""

import sys

from app.lfg import play_together_requests as _implementation

sys.modules[__name__] = _implementation
