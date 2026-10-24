"""Filesystem ownership for vanilla Elden Ring reference catalogs."""

from pathlib import Path


CATALOG_ROOT = Path(__file__).resolve().parent / "data" / "catalogs"


def catalog_root(game: str) -> Path:
    """Return the owner directory for an ER-family catalog.

    Vanilla Elden Ring data belongs to this app. Reforged catalogs are routed
    to the separate Elden Ring Reforged app.
    """
    if game == "elden_ring":
        return CATALOG_ROOT
    if game == "err":
        from app.elden_ring_reforged.data_paths import CATALOG_ROOT as err_root

        return err_root
    raise ValueError(f"Unsupported ER-family catalog owner: {game}")
