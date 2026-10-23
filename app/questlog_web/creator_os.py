"""Compatibility alias for :mod:`app.creator_os.core`."""

import sys

from app.creator_os import core as _implementation

sys.modules[__name__] = _implementation
