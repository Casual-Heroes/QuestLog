import sys
from app.stream_arena import views_site as _implementation
sys.modules[__name__] = _implementation
