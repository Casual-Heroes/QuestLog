"""Generic command name for QuestLog's scoped first-party API clients.

The original manage_lfg_api_client command remains available so deployed Phase
4 runbooks do not break.
"""

from .manage_lfg_api_client import Command
