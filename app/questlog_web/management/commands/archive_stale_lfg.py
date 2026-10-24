"""Compatibility entry point for the LFG-owned archive command."""

from app.lfg.management.commands.archive_stale_lfg import Command

__all__ = ['Command']
