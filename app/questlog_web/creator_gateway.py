import sys
from app.creator_gateway import core as _implementation
sys.modules[__name__] = _implementation
