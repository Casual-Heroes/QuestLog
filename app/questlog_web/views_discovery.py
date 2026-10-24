"""Compatibility alias for the Discovery Library implementation."""

import sys

from app.discovery_library import views_discovery as _implementation

sys.modules[__name__] = _implementation
