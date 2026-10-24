"""Compatibility entry point for the Journeys-owned command."""

from app.journeys.management.commands.ensure_journey_state_schema import Command

__all__ = ['Command']
