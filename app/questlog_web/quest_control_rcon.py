import sys
from app.admin_operations import quest_control_rcon as _implementation
sys.modules[__name__] = _implementation
