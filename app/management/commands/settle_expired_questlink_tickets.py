"""Compatibility entry point for the QuestLink-owned command."""

from app.questlink.management.commands.settle_expired_questlink_tickets import Command

__all__ = ['Command']
