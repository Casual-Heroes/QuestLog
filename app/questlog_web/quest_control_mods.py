import sys
from app.admin_operations import quest_control_mods as _implementation
sys.modules[__name__] = _implementation
