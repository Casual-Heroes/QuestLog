import sys
from app.creator_gateway import schema as _implementation
sys.modules[__name__] = _implementation
