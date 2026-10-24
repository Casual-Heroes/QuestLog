import sys
from app.stream_arena import youtube as _implementation
sys.modules[__name__] = _implementation
