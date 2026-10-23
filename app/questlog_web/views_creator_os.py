"""Compatibility alias for :mod:`app.creator_os.views`."""

import sys

from app.creator_os import views as _implementation

sys.modules[__name__] = _implementation
