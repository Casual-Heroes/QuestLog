#!/usr/bin/env python3
"""Compatibility entry point for the Fluxer-owned table setup script."""

import sys
from pathlib import Path


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from app.fluxer_guild.scripts.create_fluxer_webhook_tables import main


if __name__ == "__main__":
    main()
