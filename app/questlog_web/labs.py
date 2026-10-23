import sys
from app.labs import policy as _implementation
sys.modules[__name__] = _implementation
