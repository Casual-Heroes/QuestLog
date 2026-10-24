import sys
from app.labs import views as _implementation
sys.modules[__name__] = _implementation
