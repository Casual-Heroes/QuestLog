import sys
from app.stream_arena import eventsub as _implementation
sys.modules[__name__] = _implementation
