# Elden Ring Vins 1.9.1 integration

Archive: `erv_1_9_1_site_handoff.zip`.
SHA256: `5413ca4ea5e7106eea3afd5dcf2cd1a14fad124cad5fa9b2f71474463b6a3898`.
All 9,818 manifest members verified. Installed: 3,762 public records, including
3,139 canonical items, 257 publishable bosses and 366 NPC/dialogue records.
Six excluded boss records remain excluded. Original archive is unchanged.

## Boundaries

The installer writes only `app/runtime_data/elden_ring_vins/`. It does not execute
archive code, modify SQL tables, rotate credentials or restart services. It
rejects cross-game identity, invalid checksums, duplicate members/identities,
traversal, symlinks, oversized archives and overwriting an installed release.
Activation selects a checksum-pinned index atomically. Records are individually
checksum-verified on read. ER/ERR loaders and player state are never fallback.

Public hub: `/soulslike/elden-ring-vins/`.
Database: `/soulslike/database/elden-ring-vins/`.
Category and item routes append `/{category}/{route_id}/` to the database root.
Categories: `weapons`, `armor`, `talismans`, `goods`, `ashes`, `bosses`, `npcs`.
Breadcrumbs allow backtracking. Only supplied WebP icons are shown; inherited
icons are not guessed. Interior coordinates are not invented world-map pins.

## Alfador / Corvus

Existing Corvus read authentication applies; no new credential, scope or write
permission is introduced. Responses remain private/`no-store`.

- `GET /api/v1/corvus/games/erv/categories/`
- `GET /api/v1/corvus/games/erv/search/?q=Dagger&category=weapons`
- `GET /api/v1/corvus/games/erv/records/?category=weapons&limit=25&offset=0`
- `GET /api/v1/corvus/games/erv/records/{record_id}/`
- `GET /api/v1/corvus/erv/locations/?record_id={stable_id}&offset=0&limit=25`

Use gateway `record_id` for record-detail requests and the returned `stable_id`
for location pagination. Search/list uses compact metadata; detail resolves
the source record and first 25 placements. The location endpoint paginates the
remaining placements. Canonical URLs and user-action browser descriptors are
included. Discovery separately advertises reference and limited sheet-calculation support.
Aliases `erv`, `elden_ring_vins`, `elden-ring-vins` use this isolated adapter.

## Calculator and asset supplements

Installed calculator supplement SHA256:
`b9cdc24120d2861a9dac72a19de31871d6f8de670f9a57975a149261091e972d`.
All 13 manifest members verified; all eight decoded banks are bound to their
original installed Vins `.param` source digests. Rows are stored in a local
read-only SQLite reference index, not player/production MySQL tables. Queries
use fixed bank allowlists and parameterized row identities. Individual payloads
are checksum-verified; large banks are never sent wholesale to a model.

The independent Vins sheet calculator reproduces all eight supplied fixtures,
including intermediate channel contributions, graph values and casting scaling.
All 464 canonical weapons resolve at +0. Exact reinforcement membership gates
upgrades. Unknown weapons, invalid stats, cross-game identifiers and unvalidated
channel-scaling overrides are rejected, not guessed.

`POST /api/v1/corvus/erv/weapon-analysis/` requires existing
`corvus:calculate` authority; it is non-persistent and accepts only:

```json
{"weapon_id":1000000,"upgrade_level":25,"stats":{"strength":40,"dexterity":40}}
```

Optional damage attributes default to 10; supplied values must be integer 1–99.
Returns per-element bases/scaling/contributions, sheet AR, catalyst-only Sorcery/
Incantation scaling, requirements, evidence row IDs, release digest and item URL.
The shared site planner uses exactly the same implementation. These
are one-handed reference values, not damage per hit/cast. Buffs, resident effects,
conditional effects, status procs, requirement penalties and target defenses are
explicitly excluded. Full-build audits, boss matchups, saved builds and Journeys
remain unavailable; no ER/ERR formulas or state are substituted.

Installed asset supplement SHA256:
`3fff9622ff19c9e6f28a46f6547567b535c5d81e5e7cd5afc9265c358afd3150`.
All five manifest members verified. Includes 196 calibration rows, 2,078 inherited
icon contracts, a tile-bank manifest and an explicit-selection/persistence
boundary document. None of the installed ER WebP hashes match the required
inherited-icon WebP hashes. Matching asset files are still required; no images
are inherited by name. Tile declarations are not image payloads or independent
proof that a deployed tile bank matches. Full interactive-map activation remains
pending asset verification.

The Desktop contract does not include a migration or grant new credentials/write
scopes. Explicit Vins selection remains required; Steam app 1245620 cannot
distinguish the mods. Existing ER/ERR save locks are unchanged.

## Operations

### Vins workspace presentation

The former `vins_reference.html` placeholder UI has been removed. Its filename
temporarily contains only an inheritance shim to the new database template so
unrestarted workers do not raise missing-template errors. The game home
now inherits `elden_ring_reforged/home.html` and its shared game-home template,
with Vins teal/emerald variables. Supplied artwork is used on game-directory and
landing cards, not as a standalone hub banner. Database overview and all category
lists now render the actual `soulslike_database.html` used by ER/ERR. Item details
render `er_err_catalog_detail.html`. The custom catalog-card layout is removed.
`vins_database.html` remains only a compatibility wrapper for old workers.

The Vins builder is now a thin child of the actual `soulslike_builder.html`,
not a separate form. Equipment comboboxes, armament/armor/talisman tabs, character
columns and summary components are shared with ER/ERR. A dedicated runtime block
loads `vins_shared_builder.20261105.js` instead of the ER/ERR controller. Missing
adapter state fails closed; it never boots an ER fallback. Other games keep their
original runtime. Vins catalog adapters use only Vins records; shared weapon-type
labels are schema labels, not cross-game equipment values.

The protected site adapters are `/api/soulslike/vins/catalog/{category}/` and
`/api/soulslike/vins/build-analysis/`. Hub policy protects both; calculations do
not write builds or sessions. Existing Corvus credentials/contracts are unchanged.

`/soulslike/elden-ring-vins/builder/` supports Vins-scoped attributes, six weapon
slots, weapon upgrades, armor slots and four talisman slots. It calculates native
weapon AR/casting scaling, armor-only negation/poise and known equipment weight.
Unknown weights are reported as missing, not silently counted as verified zero.
Browser drafts require an explicit button and use the isolated
`questlog.erv.draft.v2` namespace. No server build writes, Journeys or save locks
are changed. Canonical `/soulslike/builder/?game=erv` dispatches to this workspace;
calculation requests remain on Vins-specific routes, never the default ER planner.

Presentation regression evidence: 153 focused tests passed. Local Chromium
checks passed for the shared overview, boss statistics table, comparison removal,
equipment selection, attribute recalculation and explicit device draft saving.
At 390px, the Character, Equipment and Summary tabs work without document
overflow. No browser exceptions or ER/ERR data requests occurred. Static
collection completed; production service reload and authenticated live-page
acceptance remain separate operator steps.

The original archive also contains `evidence/boss_phase_contracts.json`; it was
missed in the initial reference-only integration. The checksum-pinned projection
now exposes the 138 encounter contracts to the planner, including resolved base
NPC phase HP, defenses and negation. These are explicitly **base** values, not
final effect-resolved boss matchups. Attached/event/conditional effect chains,
damage per selected attack, status procs and holistic build modifiers are still
pending. The workspace must not imply those calculations are complete.

Boss evidence installation uses `install_erv_boss_evidence ORIGINAL_ARCHIVE` and
requires the archive digest already pinned by the installed Vins release.

Install: `python manage.py install_erv_release ARCHIVE --activate`.
Supplement install: `python manage.py install_erv_supplement KIND ARCHIVE`, where
KIND is `calculator` or `asset_contract`. Existing releases cannot be overwritten.
No migration. Collect static normally. Only the operator restarts production.
Installed files, passing tests and live verification are separate states.
A failed initial installer index is retained in quarantine, not active/public.
