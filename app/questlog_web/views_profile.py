"""Compatibility alias for the Communities and Social application."""

import sys

from app.communities_social import views_profile as _implementation


sys.modules[__name__] = _implementation
