import sys
from app.stream_arena import twitch as _implementation
sys.modules[__name__] = _implementation
