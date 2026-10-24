"""Compatibility alias for :mod:`app.creator_os.operating`."""

import sys

from app.creator_os import operating as _implementation

sys.modules[__name__] = _implementation
