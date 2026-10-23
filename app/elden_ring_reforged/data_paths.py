"""Filesystem ownership for Elden Ring Reforged release data."""

from pathlib import Path


DATA_ROOT = Path(__file__).resolve().parent / "data"
CATALOG_ROOT = DATA_ROOT / "catalogs"


def data_file(name: str) -> Path:
    return DATA_ROOT / name
