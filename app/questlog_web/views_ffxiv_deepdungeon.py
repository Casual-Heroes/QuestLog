"""Compatibility import for the extracted FFXIV application."""

from app.ffxiv import views_ffxiv_deepdungeon as _implementation

for _name in dir(_implementation):
    if not _name.startswith("__"):
        globals()[_name] = getattr(_implementation, _name)
