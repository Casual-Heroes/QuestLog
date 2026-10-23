import sys
from app.stream_arena import rewards as _implementation
sys.modules[__name__] = _implementation
