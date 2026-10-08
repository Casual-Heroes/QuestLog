"""Registered entry point for QuestLog's stale-group archive worker."""

from app.questlog_web.management.commands.archive_stale_lfg import Command


__all__ = ["Command"]
