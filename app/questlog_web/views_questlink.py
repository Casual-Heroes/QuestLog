"""Compatibility alias for :mod:`app.questlink.views`."""

import sys

from app.questlink import views as _implementation

sys.modules[__name__] = _implementation
