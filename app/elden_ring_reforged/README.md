# Elden Ring Reforged app

This Django app owns the Elden Ring Reforged product surface while preserving
its existing public URLs and route names.

Owned here:

- ERR landing-page entry point and configuration
- ERR database, spell-detail, catalog-detail, map, and difficulty API routes
- ERR release data and generated reference catalogs
- ERR player-style boss audit and regulation-region logic
- ERR-only management commands and focused tests

Shared Soulslike infrastructure remains in `app.questlog_web` or
`app.soulslike` when more than one game uses it. That includes the common
database renderer, builder and journey systems, map renderer, access helpers,
and the shared spell-detail presentation.

The former ERR data copies under `app/questlog_web/data` are retained only as a
temporary deployment compatibility layer. Remove them after the restarted
service has been verified against this app-owned data location.
