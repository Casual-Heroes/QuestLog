"""Compatibility entry point for the LFG-owned command."""

from app.lfg.management.commands.backfill_lfg_schema_snapshots import Command

__all__ = ['Command']
