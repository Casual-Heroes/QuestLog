import sys
from app.creator_gateway import prompt_safety as _implementation
sys.modules[__name__] = _implementation
