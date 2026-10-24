import sys
from app.stream_arena import catalog as _implementation
sys.modules[__name__] = _implementation
