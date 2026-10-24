import sys
from app.stream_arena import schema as _implementation
sys.modules[__name__] = _implementation
