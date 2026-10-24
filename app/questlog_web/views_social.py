"""Compatibility alias for the Communities and Social application."""

import sys

from app.communities_social import views_social as _implementation


sys.modules[__name__] = _implementation
