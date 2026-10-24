"""Compatibility entry point for the QuestLink-owned command."""

from app.questlink.management.commands.ensure_questlink_schema import Command

__all__ = ['Command']
