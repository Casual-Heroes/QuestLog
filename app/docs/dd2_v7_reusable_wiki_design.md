# Dragon's Dogma 2 V7 reusable wiki design

Status: accepted implementation design

Authority: `dd2-25290080-site-v7-master-join-corrected`, revision 2,
Steam build `25290080`.

## Existing contracts to retain

- `/soulslike/` remains the public shell and game selector.
- `/soulslike/builder/?game=dragons_dogma_2` remains the only builder entry.
- `/api/soulslike/` remains the API namespace.
- `soulslike_games.py` remains the public game registry.
- SQLAlchemy `get_db_session()` and parameterized `text()` statements remain
  the persistence boundary. No Django models or second account system are
  introduced.
- Existing session authentication, CSRF middleware, sharing semantics, and
  the inline saved-build experience remain authoritative.

## Reuse map

| Concern | Shared implementation | DD2 adapter responsibility |
| --- | --- | --- |
| Game identity and navigation | `soulslike_games.py` | Metadata, capabilities, theme namespace |
| Wiki routes and templates | `game_wiki.py`, `views_game_wiki.py` | Entity projections and field groups |
| Search | Shared bounded database query | Spoiler-safe indexed text |
| Entity relations | `sl_wiki_relations` stable-ID graph | DD2 relation import mapping |
| Spoilers | Server projection before templates or JSON | DD2 supplied policy and safe labels |
| Assets | Shared manifest-only asset response | DD2 sprite ID and fixed PNG metadata |
| Import | Shared release/entity/relation tables | V7 schema validation and normalization |
| Builder shell | Canonical `/soulslike/builder/` dispatch | DD2 slots, vocation masks, skills and enhancements |
| Saved builds | Shared wiki-build persistence | DD2 state validation and presentation |
| Matchups | Shared entity/detail shell | Verified DD2 ordinary physical/magick adapter |

## Storage and publication

The import is build-pinned by `(game_id, steam_build_id, stable_id)`. A release
is staged in generic `sl_wiki_*` tables and becomes visible only when its
release row is switched to `active` after every count, uniqueness, master join,
asset, and relation check passes. Previous active data remains readable until
that final switch, which makes failed imports non-public and rollback-safe.

Source records are stored as canonical JSON in `sl_wiki_entities`; searchable,
spoiler-safe labels and bounded search text are separate indexed columns.
Relations use source and target stable IDs only. The two excluded enhancement
keys, 1014 and 2008, are retained in the import receipt and never inserted as
public entities, profiles, search rows, builder choices, or routes.

Validated PNGs are copied to an immutable release directory only from paths in
the verified icon manifest. Asset responses resolve through `sl_wiki_assets`,
recheck the stored hash and MIME, and never accept a filesystem path or remote
URL from a request.

## Public routes

- Dragon's Dogma 2 home/database: the named database route under
  `/soulslike/database/dragons-dogma-2/`.
- Shared entity indexes and details stay below that existing database route.
- Search and compact entity projections stay under `/api/soulslike/wiki/`.
- The builder remains `/soulslike/builder/?game=dragons_dogma_2`.

Detail URLs use stable opaque keys, not concealed names. Default responses are
projected server-side, so hidden names, descriptions, icons, relations,
breadcrumbs, metadata, search text, and analytics labels are absent until a
valid reveal preference is applied.

## Builder state

DD2 state is versioned and contains vocation ID, weapon/armor/ring selections,
weapon/core skills, augments, and one atomic enhancement path per enhanceable
item. Vocation compatibility is enforced from supplied job IDs and vocation
masks on both catalog projection and save. Saved state is normalized against
the active build before insert or update; unknown IDs, excluded enhancement
profiles, wrong slots, and incompatible equipment fail closed.

Local drafts use a release-scoped key. Account saves, duplicate/edit/delete,
visibility, share tokens, and public reads use the existing session and CSRF
conventions. Loading a public build never grants mutation rights.

## Calculation boundary

Only raw player progression, vocation corrections, equipment/enhancement
contributions, ordinary physical damage, ordinary magick damage, and supplied
enemy/boss defense/status inputs may produce numbers. Raw decimals remain
unrounded internally. Guard, perfect guard, fixed damage, unusual minimum
damage, weak-point branches outside golden observations, and full combat
simulation return an unavailable result with provenance.

## Release gates

Publication requires exact V7 R2 counts, a second idempotency run, zero active
orphan enhancement profiles, zero required dangling relations, spoiler-leak
tests across HTML/API/search/metadata/cache, authorization tests, ER/ERR and
other-game regressions, accessibility evidence, security scans, a migration
rollback exercise, and a final implementation receipt. Source validation,
repository release, database import, process reload, and public deployment are
reported separately.
