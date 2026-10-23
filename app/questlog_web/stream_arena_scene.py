import sys
from app.stream_arena import scene as _implementation
sys.modules[__name__] = _implementation
