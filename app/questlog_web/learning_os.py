"""Compatibility alias for the LearningOS domain service."""

import sys

from app.learning_os import core as _implementation

sys.modules[__name__] = _implementation
