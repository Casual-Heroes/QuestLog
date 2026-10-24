import sys
from app.stream_arena import chaos as _implementation
sys.modules[__name__] = _implementation
