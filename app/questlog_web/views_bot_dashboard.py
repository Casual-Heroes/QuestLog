"""Compatibility alias for the extracted Fluxer Guild dashboard views.

The module object is aliased, rather than copying names, so existing patch
targets continue to modify the globals used by the extracted view functions.
"""

import sys

from app.fluxer_guild import views as _fluxer_views


sys.modules[__name__] = _fluxer_views
