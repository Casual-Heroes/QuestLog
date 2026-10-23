import sys
from app.stream_arena import views_api as _implementation
sys.modules[__name__] = _implementation
