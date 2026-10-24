"""Compatibility alias for the Discovery Library game-library implementation."""

import sys

from app.discovery_library import views_game_library as _implementation

sys.modules[__name__] = _implementation
