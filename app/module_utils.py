"""
QuestLog - Module Utilities
Helper functions for checking module access.
"""

import time
import logging
from .db import get_db_session
from .models import GuildModule, Guild
from .modules_config import MODULES

logger = logging.getLogger(__name__)


def has_module_access(guild_id, module_name):
    """
    Check if a guild has access to a specific module.

    Args:
        guild_id: Discord guild ID
        module_name: Module identifier (e.g., 'lfg', 'discovery')

    Returns:
        bool: True if guild has active access to the module
    """
    try:
        with get_db_session() as db:
            # Check if guild has VIP status (gets everything for free)
            guild = db.query(Guild).filter_by(guild_id=int(guild_id)).first()
            if guild and guild.is_vip:
                return True

            # Check if module exists in database and is active
            module = db.query(GuildModule).filter_by(
                guild_id=int(guild_id),
                module_name=module_name,
                enabled=True
            ).first()

            if not module:
                return False

            # Check expiration
            if module.expires_at and module.expires_at < int(time.time()):
                return False

            return True
    except Exception as e:
        logger.error(f"Error checking module access for guild {guild_id}, module {module_name}: {e}")
        return False


def has_any_module_access(guild_id):
    """
    Check if a guild has access to ANY module.

    Args:
        guild_id: Discord guild ID

    Returns:
        bool: True if guild has active access to at least one module
    """
    try:
        with get_db_session() as db:
            # Check if guild has VIP status (gets everything for free)
            guild = db.query(Guild).filter_by(guild_id=int(guild_id)).first()
            if guild and guild.is_vip:
                return True

            # Check if any module exists in database and is active
            modules = db.query(GuildModule).filter_by(
                guild_id=int(guild_id),
                enabled=True
            ).all()

            if not modules:
                return False

            # Check if at least one module is not expired
            current_time = int(time.time())
            for module in modules:
                if not module.expires_at or module.expires_at > current_time:
                    return True

            return False
    except Exception as e:
        logger.error(f"Error checking any module access for guild {guild_id}: {e}")
        return False


def get_guild_modules(guild_id):
    """
    Get all active modules for a guild.

    Args:
        guild_id: Discord guild ID

    Returns:
        list: List of active module names
    """
    try:
        with get_db_session() as db:
            modules = db.query(GuildModule).filter_by(
                guild_id=int(guild_id),
                enabled=True
            ).all()

            # Filter out expired modules
            current_time = int(time.time())
            active_modules = [
                m.module_name for m in modules
                if not m.expires_at or m.expires_at > current_time
            ]

            return active_modules
    except Exception as e:
        logger.error(f"Error getting guild modules for guild {guild_id}: {e}")
        return []


def get_module_stats(guild_id):
    """
    Get statistics about module usage for a guild.

    Args:
        guild_id: Discord guild ID

    Returns:
        dict: Module statistics
    """
    try:
        with get_db_session() as db:
            modules = db.query(GuildModule).filter_by(
                guild_id=int(guild_id)
            ).all()

            active_count = sum(1 for m in modules if m.is_active())
            total_modules = len(MODULES)

            return {
                'active_modules': active_count,
                'total_modules': total_modules,
                'modules': [
                    {
                        'name': m.module_name,
                        'enabled': m.enabled,
                        'active': m.is_active(),
                        'expires_at': m.expires_at,
                        'activated_at': m.activated_at,
                    }
                    for m in modules
                ]
            }
    except Exception as e:
        logger.error(f"Error getting module stats for guild {guild_id}: {e}")
        return {
            'active_modules': 0,
            'total_modules': len(MODULES),
            'modules': []
        }
