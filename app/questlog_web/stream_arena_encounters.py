import sys
from app.stream_arena import encounters as _implementation
sys.modules[__name__] = _implementation
