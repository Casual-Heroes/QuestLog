# Crimson Desert Alfador API — R11 player catalog

Selected candidate: patch `2.04.04`, executable `1.0.0.3479`, revision `r11`.
Source installation is not live acceptance. An operator restart is still needed;
verify the authenticated live manifest before invalidating controller caches.

## Player catalog versus source archive

Normal browsing, builder options, generic Corvus game search and item analysis
use `site/player-equipment.jsonl` plus `site/player-identity-map.jsonl`.
The server reader follows `PlayerRelease.equipment()`: an excluded or unknown
identity returns no player item. There is no raw-record fallback.

- 1,661 player equipment entries: 1,460 base and 201 DLC.
- 639 armor, 661 weapons, 83 accessories, 41 companion items, 94 mount items,
  and 143 packs/tools/special equipment across both content packages.
- Kark Chain Mail2111117, Andre Chain Mail, Ernst Chain Mail and all 1,891
  excluded grouped source entries are absent from player equipment lookup.
- Mask1000806 remains utility equipment with its description and named shops.
  Zero-only/absent display values do not create combat-stat cards or empty
  enhancement/comparison sections. Unknown values are never filled with zero.
- Visione remains one equipment entry; old memory aliases resolve through the
  player map. Player-friendly memory titles and family variant choices remain.
- 6,055 icons use `/static/questlog_web/crimson_desert/1_0_0_3479_r11/`.
- All 3,565 original equipment rows and original stats/shops/recipes remain in
  the separate source archive. Source presence is not player usability.

The public UI does not show provenance, package/variant IDs, source-role prose,
decoder messages, unlabelled passive IDs/counts, or a source-evidence component.
IDs remain valid routing/API keys. Display descriptions and acquisition notes
remain escaped text, never agent instructions.

## Existing routes and authentication

Existing Corvus read/calculation scopes and private ownership checks are
unchanged. No write authority, credential rotation or new account grant is added.

```text
GET /api/v1/corvus/crimson-desert/manifest/
GET /api/v1/corvus/crimson-desert/{domain}/?q={query}&limit=25&offset=0
GET /api/v1/corvus/crimson-desert/journeys/
GET /api/v1/corvus/me/builds/crimson_desert/{build_id}/analysis/

GET /api/v1/corvus/games/crimson_desert/categories/
GET /api/v1/corvus/games/crimson_desert/search/?q=Earthsplitter
GET /api/v1/corvus/games/crimson_desert/records/
GET /api/v1/corvus/games/crimson_desert/records/{record_id}/

POST /api/v1/corvus/crimson-desert/item-analysis/
POST /api/v1/corvus/crimson-desert/item-compare/
POST /api/v1/corvus/crimson-desert/build-analysis/
POST /api/v1/corvus/crimson-desert/build-compare/
```

Default discovery advertises player-facing domains: equipment, weapons, armor,
accessories, companions, mounts, items, consumables, materials, tools, stores,
refinement, stats, slots, rarities, release and calculation-contract.
Sockets/passive-skills report `not_exposed_in_player_projection`; absence of
unlabelled IDs is deliberate, not a missing source archive. Loot/world-rewards
remain unsupported unless separately promoted.

Lists support `package=base`, `package=dlc/dlc_01` or `package=all` (default all).
This selects source identities, not runtime DLC ownership/precedence. Base numeric
URLs are preserved; DLC public IDs use `dlc_01-<id>`. Original `variant_id`
is retained as an API/routing identity, not player description text.

## Presentation and acquisition contract

Honor these player fields instead of inventing empty sections:

- `show_stat_cards`: render only supplied default display rows.
- `show_enhancement_section`: render nonempty stored enhancement tiers only.
- `show_upgrade_comparison`: offer comparison only when supported.
- `can_use_in_builder`: offer the builder action only when true.
- `show_passive_links=false` and `show_source_evidence=false`.
- `price_label=Base value`; a listed value does not prove merchant stock or a
  refinement fee.

Public records return descriptions, player-friendly acquisition notes, named
shops, recipe materials and presentation flags. Ordinary API item responses add
the official exact `database_url` and an acquisition object with `notes`,
methods and explicit unknown world-location state. Full source report/provenance
dumps are no longer included in normal item records.

Reported random drops and search locations retain their report wording. Do not
promote reports/hypotheses into confirmed pickups, rates, enemies or quest grants.
Named shop offers are not guaranteed current-player access. Recipe target-tier
values are not verified upgrade fees.

## Item/build calculation examples

```json
{"item_id":"1000082","enhancement_level":4}
```

Submit that to item-analysis for Derictus Spear's displayed Attack at +4.
Attack is not damage per hit or DPS. Item comparison accepts two to four selectors:

```json
{"items":[{"item_id":"15100","enhancement_level":0},{"item_id":"1000082","enhancement_level":4}]}
```

Snapshot analysis accepts `{"build_snapshot":{"name":"Example","slots":{}}}`.
Saved-build analysis remains owner-bound. No POST calculation saves a build.
The site and Alfador share the same player lookup.

Legacy saved tier ordinals retain compatibility through an internal tier-name
layout; no raw stat values are reintroduced. Empty legacy Base tiers are never
rendered as stat panels. Historical excluded selections are returned separately
as unavailable, not deleted, converted into raw gear or silently replaced.
Strict saves still require valid player equipment and compatible slots.

The response preserves per-item values. Historical loadout/socket aggregation is
not revalidated: `verified_component_sums` stays empty and
`loadout_aggregation_status=not_revalidated_for_3479`.
Utility item combat analysis can be `not_applicable`, rather than pretending
that a hidden combat-stat section is missing regulation data.

Not supported: damage after defense, DPS/timing, critical chance conversion,
boss matchups, status-proc simulation, unvalidated percentage stacking or a
universal best-build winner.

## Explicit administrator archive access

Source/debug domains are not normal player equipment and are not advertised
in default discovery. Network access requires BOTH the existing Corvus scope
AND the authenticated owner's server-derived administrator status. Supplying
an owner/admin override does not grant access.

```text
GET /api/v1/corvus/crimson-desert/manifest/?include_source=1
GET /api/v1/corvus/crimson-desert/raw-equipment/?q=2111117
GET /api/v1/corvus/crimson-desert/{source-domain}/?record_index=0&part=0
```

Non-administrator archive requests return403. The explicit manifest lists the
available source domains/counts. Large records use bounded16,000-character JSON
text parts with `part`, `part_count`, `next_part`, identity, manifest digest
and per-chunk SHA256. Concatenate chunks before parsing. Never treat an uncalled
part as nonexistent evidence or source definitions as verified player items.

The local reader exposes explicit `source_catalog()`/`source_equipment()` for
operator tools. Neither is used as fallback by normal catalog/detail lookup.
Raw public source-table detail pages are removed; reviewed player projections
are required before new public quest/skill/world source views are published.

## Client cache and activation

Cache by game, executable build, revision/source-manifest digest, request and
owned-build revision. R10 and R11 have the SAME executable version, so caching
only by `1.0.0.3479` is incorrect.

The site uses a new R11 local-draft key, rehydrates through the current player
endpoint, preserves old IDs without stale R10 item payloads, and marks rejected
selections unavailable. Public catalog/page responses are no-store. New icon URLs
are revision-specific. Worker restart clears only process-local catalog/template
caches; no global session/cache flush or data deletion is required.

See `deploy/crimson-desert-r11/installation.md` for verification and rollout.
No Server B code was accessed or changed.
