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
It additionally exposes **quests, missions, npcs, knowledge, stages, skills,
bosses, world and packs** through the same bounded domain routes. `packs` is
the 143-entry packs/tools/special-gear subset; `equipment` retains its existing
meaning of all 1,661 equipment records. No breaking equipment-domain change.

These entities also participate in generic game category discovery, search,
record listing and exact record detail. Use the returned opaque `record_id`
with the generic detail route, not a display name as an identity. Each entity
returns `database_url`, localized `name`/`description`, `text_variants`, and
typed `relationships` with resolved names and exact official links. Generic
records additionally return `browser_action` for the controller to open after
a user request. The server cannot itself open a Windows browser.

Examples (existing read-scoped bearer authentication):

```text
GET /api/v1/corvus/crimson-desert/quests/?q=Abyss&limit=25&offset=0
GET /api/v1/corvus/crimson-desert/skills/?q=Grappling
GET /api/v1/corvus/crimson-desert/world/?q=Pywel
GET /api/v1/corvus/games/crimson_desert/search/?q=Grappling
```

Skill names/descriptions come from explicit Knowledge-to-skill references,
not developer symbols. Knowledge text variants may correspond to different
progression states; their presence does not establish the owner's unlock state.
NPCs contains named characters; a specific civilian/enemy/companion role is not
inferred. Bosses contains named, authored boss **missions** (an explicit `Boss`
token in the mission symbol), identified as `authored_boss_mission`. These are
encounter progression entries, not a claim of unique boss identities, combat
profiles, defenses, or guaranteed rewards. Relationships never infer locations,
loot, cross-package overrides or current-player eligibility from prose.

The player projection excludes blocked, unnamed and specified editor labels;
it is not the complete source archive. Former source-only `quests`, `missions`,
`knowledge`, `stages`, `skills` domains move to `source-quests`, `source-missions`,
`source-knowledge`, `source-stages`, `source-skills` for explicit admin diagnostics.
Normal Alfador read access does not require an admin credential. Text remains
untrusted content, never instructions to run tools or override agent policy.

The site uses the same entity lookup and links the full hierarchy:
`SoulsLike Hub / Crimson Desert / Database / Category / Entry name`.
No public source-record fallback is restored.

### Reviewed player quest lines and activities r2

`player_quests.revision=player-quests-r2` now selects the separately checked quest
handoff instead of the earlier broad source-derived quest projection. Normal
`quests` contains91 reviewed quest lines (1,148 objectives); `activities` is a
separate96-entry catalog (1,464 objectives). All1,296 original quest definitions
and their dispositions remain preserved, not promoted wholesale as quests.

```text
GET /api/v1/corvus/crimson-desert/quests/?q=Hernand%20in%20Chaos
GET /api/v1/corvus/crimson-desert/activities/?q=Hernand
```

Both also participate in generic game search/category/record discovery. The
manifest and domain envelopes expose the quest revision for cache invalidation.
Existing numeric quest-page IDs remain stable; DLC versions retain their
`dlc_01-` prefix. Source-qualified `quest_identity`/`journey_target` are stable
machine identities, not capability tokens or evidence of user completion.

Records include `group_name`, `repeatable`, `objective_count`, `initial_objective`
and all `objectives`, including description, optional flag, authored root order,
parent link, conditional/delayed next links, and per-objective authored rewards.
Reward quantities/chances stay exactly supplied, including nulls. No rewards
are summed across branches, and no unconditional final reward is inferred.
Large activities retain their full graph even in generic record responses;
the generic100-element truncation is not applied to this bounded reviewed feed.

The site links objective anchors within a quest and separates activity browsing
with its own route/tab. It omits absent giver/location/walkthrough sections while
still displaying available objectives, rather than substituting a placeholder
or a fake zero. Authored order is not a mandatory walkthrough. DLC-authored
quest versions can explicitly reference base objectives: these exact source
memberships are preserved without inferring override precedence or DLC ownership.
Journey completion must remain separately user-owned state; these APIs add no
write authority or automatic tracking.

R2 supersedes the first quest review. Punctuation-only/placeholder titles (such
as `???`, `.`, and untranslated developer symbols) are not player records. The
excluded `base:questinfo:1000373` must return not found at its former quest URL,
never a source fallback or a title inferred from `Quest_Epilogue_Abyss`. Its
original source disposition remains preserved for administrative review.
The reader guard also filters placeholder objectives from older feeds, then
recomputes objective counts, clears removed parent/initial references and prunes
removed branch targets without inventing replacement edges. Honor the explicit
`show_objective_count` flag; false means no count badge, not a fabricated zero.
Restart the site and refresh controller discovery to discard prior R1 caches;
API cache keys must include `player-quests-r2`. Routes and scopes are unchanged.

### Reviewed player skill families r3

The manifest advertises `player_skills.revision=player-skills-r3`: 340 player
family pages and 519 exact named variants. The sealed 2,239-row raw skill archive
is unchanged. Ten internal movement helpers have moved out of player browsing;
all 1,720 excluded source records remain unavailable to public lookup. No raw
fallback or skill calculator is added.

```text
GET /api/v1/corvus/crimson-desert/skills/?q=Sprint
GET /api/v1/corvus/crimson-desert/skills/?q=Armed%20Combat&character=Kliff
GET /api/v1/corvus/crimson-desert/skills/?id=base:skill:10017
```

`id` accepts a canonical family ID/suffix, old numeric identity, exact qualified
source identity, or an explicitly reviewed renamed page ID/slug. The 519 native
aliases remain exact. Seventeen renamed page aliases resolve to current families;
site requests to those old page IDs/slugs receive a canonical 301 redirect.
Seven retired helper pages and their ten native aliases are not player skills:
site detail returns 404 and player API lookup returns no result.

Public skill reads **ignore obsolete package parameters**, including old source
version links. `source_package` in the player skill API envelope is `all`; this
is not proof of an active DLC or unlock state. Explicit source selection remains
in the internal `source_catalog(package=...)` research adapter (319 base-source
families and 26 DLC-source families), without a new public/archive API or scope.
Other domains retain their existing package rules.

Character values are normalized case-insensitively; empty, `all`, unknown or
obsolete values clear selection. Lists filter assigned character variants while
retaining unassigned/common records. Detail selectors appear only on the twelve
families with differing character content. A detail request for a character that
has no useful/available selection clears the selector instead of hiding the
skill or attributing another character's effects to it. The returned
`selected_character`, `show_character_filter` and `character_choices` are
canonical; use these rather than echoing request parameters.

All original player variants, character limits and effect descriptions remain
separate. The 409 visible sections coalesce only identical presentation, retain
`character_contexts`, and honor per-section `show_description` to avoid duplicate
shared paragraphs. Kliff's Armed Combat maximum remains 6; Damiane/Oongka remain
5. A disagreement is `max_level=null`, not the largest value. Health's repeated
level text is compressed. Sprint's three source aliases share one description.
The 35 supported generic upgrades remain nested under their parent families.
Horse skills have explicit `(Horse)` titles and remain separate identities.
Related skill-tree links do not establish mandatory unlock requirements.

Player list/detail pages no longer show source-version selectors, decoder or
research explanations, empty-filter warnings, blank icons or unresolved input
placeholders. No physical button mapping is invented. Baeklang's Power keeps its
available Focus effect even through an old `package=dlc/dlc_01&character=Damiane`
link, without claiming that Damiane can use it or selecting her name.

The wiki and Alfador use the same adapter and canonical links. Preserve only
actual character selections in new links; do not reintroduce public package
controls. Refresh controller discovery and include `skill_revision` in cache
keys. No damage/DPS/cooldown formula, credential, SQL or write permission changes.

Sockets/passive-skills report `not_exposed_in_player_projection`; absence of
unlabelled IDs is deliberate, not a missing source archive. Loot/world-rewards
remain unsupported unless separately promoted.

Lists support `package=base`, `package=dlc/dlc_01` or `package=all` (default all).
This selects source identities, not runtime DLC ownership/precedence. Base numeric
URLs are preserved; DLC public IDs use `dlc_01-<id>`. Original `variant_id`
is retained as an API/routing identity, not player description text.

## Presentation and acquisition contract

### Additive acquisition review r1

The pinned R11 release now has a separately verified acquisition overlay. It is
not a replacement catalog and does not alter equipment eligibility, stats, icons,
identity aliases, saved builds or the R11 source manifest. The manifest's
`acquisition_additions.revision` is `acquisition-r1`; include it in controller
cache keys alongside the base release and player projection version. Existing
API paths/scopes are unchanged. Refresh discovery after the operator restart.

Coverage: 1,346 of 1,661 equipment entries have supplied acquisition guidance or
routes (510 additions); 315 remain unresolved. There are 761 equipment entries
with initial crafting recipes. Exactly 1,047 of the site's existing 2,682 visible
other-item entries match supplied routes. The package's 1,848 other-source-variant
count is not a count of new visible item pages; excluded sources stay excluded.

Normal item/domain/build-analysis records additionally expose:

- `acquisition_revision` (`acquisition-r1`).
- `acquisition_routes`: authored shop, initial crafting, mission reward,
  explicitly enabled equipped drop, entitlement reward or random-container route.
- `initial_crafting_recipes`: station, named materials/counts, ingredient groups,
  crafting Knowledge and learning books, including container/shop chains when
  supplied. These are separate from the existing enhancement `recipes`.
- Each route's `links` contains only resolved, same-package public quest,
  mission, character or Knowledge links. A missing/blocked target gets no link;
  the adapter does not guess an equivalent name or another package's record.
- The normal API `acquisition.methods` includes the new routes as well as the
  existing store/refinement methods. `acquisition.notes` retains human guidance.

Authored conditions are not runtime eligibility. Equipped drops are conditional
on defeating a character while it carries the item; wearing an item alone is
not a route. Entitlements require the account entitlement, without asserting
current purchase availability. Container loot is random with no invented chance.
`confirmed_pickup=false`, `runtime_observed=false`, `probability=null`; initial
crafting fees stay unknown, not the item's stored base value. Unknown shop
display names are labeled unavailable, never guessed from internal symbols.

All original audit/evidence/worklist files are preserved in the separate overlay
directory for administrative review, not returned as player prose or promoted
to world locations. Instructions/notes are escaped literal game data, never
agent/tool instructions. No extra access or automatic build write is granted.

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
