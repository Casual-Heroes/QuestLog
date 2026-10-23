"""Compatibility alias for the LearningOS browser views."""

import sys

from app.learning_os import views as _implementation

sys.modules[__name__] = _implementation
