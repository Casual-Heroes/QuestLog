import sys
from app.admin_operations import views_admin as _implementation
sys.modules[__name__] = _implementation
