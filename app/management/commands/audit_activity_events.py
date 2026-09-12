"""Django command entry point for the QuestLog activity integrity audit."""

from app.questlog_web.management.commands.audit_activity_events import Command


__all__ = ['Command']
