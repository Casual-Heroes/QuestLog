"""Compatibility alias for the Fluxer-owned webhook service."""

import sys

from app.fluxer_guild import webhooks as _fluxer_webhooks


sys.modules[__name__] = _fluxer_webhooks
