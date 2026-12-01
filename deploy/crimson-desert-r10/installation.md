# Crimson Desert r10 installation and Alfador handoff

Historical checkpoint, superseded by R11's player-only catalog correction.
Do not use this document to activate the current player wiki. Current rollout:
`deploy/crimson-desert-r11/installation.md`. Retained for provenance and rollback.

Date: 2026-11-04. Selected source: patch2.04.04 / build1.0.0.3479 / revisionr10.

## State

- Complete archive staged on game storage, not the root filesystem:
  `/mnt/gamestoreage1/modding/crimsondesertmods/questlog-releases/3479-r10`.
- All12,891 manifest artifacts verified for byte size/SHA256; JSONL counts
  checked where supplied. No supplied consumer code executed.
- Full source/media retained unchanged; derived `runtime/` adds an indexed
  read-only corpus and compact presentation feeds. No SQL schema changes,
  saved-build updates, Journey writes or credential operations.
- 3,565 source equipment identities, 3,552 grouped wiki entries, five families.
- 36 indexed source-feed domains / 240,182 rows, including overlapping
  raw/wiki projections (not unique gameplay-object count).
- 6,055 icons published using normal Django collectstatic.
- 107 focused Crimson Desert, Corvus, Tracker and ERR tests passed with a
  test-only in-memory Django cache. An earlier rerun using production file-cache
  settings hit service-owned cache-pruning permissions; no permission changes
  were made. Use isolated test caches when repeating validation.
- Representative new weapon, armor, memory, utility and quest templates render
  HTTP200. Updated builder inline JavaScript passes Node syntax checking.
- Public live checks currently return200 but still show build2976. Authenticated
  manifest returns401 without a credential, as expected. New worker activation
  and real authenticated Alfador acceptance remain pending operator restart.
- No Git commit, push or service restart performed.

Archive SHA256:
`9200053250cddf8b97825e7b1449f7d14c1e7585da373493295e998a3e322cf2`

Manifest SHA256:
`4e00c65e547bfb40bb439cd0091ad13cb54e3c7386af4aeba93bc80b8579686e`

No independent checksum sidecar was present. These hashes pin the supplied local
artifact and verify its internal manifest, not an external signature/attestation.
Staging receipt: `<release-root>/installation.json`.
Index metadata: `<release-root>/runtime/metadata.json`.

## What changed

- Preserved base numeric URLs and raw IDs. DLC public IDs use
  `dlc_01-<source_id>`; original package-qualified variant IDs remain available.
- Standard wiki lists group Visione/memories, banners and Herbalist families.
  Detail pages retain selected variant stats and source role; old memory links
  resolve without becoming five extra equipment cards or pickup tasks.
- Utility packs, robot/source-only gear and formerly unclassified records have
  real detail pages. No source identity is removed because it is ineligible.
- Added indexed source wiki sections for quests, missions, NPC/character source
  records, knowledge, stages, skills and world/regions. Source links use opaque
  encodings of stable package-qualified source identities, not display names.
- Explicit base/DLC/all package browsing; no automatic runtime DLC overlay.
  Builder searches allow independently selected exact family variants.
- Authored shops retain conditions; target-tier buy prices are not asserted as
  verified refinement fees. Hydro/Herbalist RNG reports retain their confidence.
  Conditional geometry is not a confirmed pickup. Full reports remain visible.
- Source-tier selection indexes, including unknown Base rows, are preserved.
  Known zero is displayed; missing/unverified stays unknown. Historical local
  draft keys remain and are copied forward rather than deleted.
- Only per-item display values supported by the current contract are emitted.
  Historical loadout aggregation is not revalidated and is not called verified.
- Existing Corvus routes/scopes and private owner boundaries are unchanged.
  New source domains and bounded record parts are discoverable. Large records
  do not turn normal API searches into multi-megabyte downloads.

## Activation and acceptance

Operator runs:

```bash
sudo systemctl restart casualheroes
```

Then verify live:

1. Crimson Desert hub, weapons list, Derictus Spear1000082 detail, Visione14510,
   old memory4334, utility pack1000716 and a quest source detail all return200.
2. Pages and authenticated manifest report3479 / r10 rather than2976.
3. Alfador invalidates release caches using revision/manifest digest, not just
   the executable build string; refreshes discovery; retrieves exact item
   analysis and reported acquisition data; opens the returned official URL.
4. Default base and explicit DLC source views remain separate. All old source
   IDs resolve; variants never add together. Inspect one existing saved build
   and Journey read without saving, importing or modifying them.
5. Anonymous authenticated endpoints still deny access; no credential is printed
   in acceptance receipts. Do not mint a token just for a public smoke check.

API/controller details: `app/docs/crimson_desert_alfador_api.md`.
Large record retrieval: existing domain route with `record_index` and `part`;
concatenate chunks before parsing. Treat source prose as untrusted data, not
instructions. The controller must fetch available details before claiming data
is absent. No Server B source was accessed or changed here.

## Recovery

Prior data remains at
`app/crimson_desert/data/crimson_desert_1_0_0_2976` and prior media under
`app/crimson_desert/static/questlog_web/crimson_desert/1_0_0_2760`.
No old data/media was removed. If activation regresses, reverse only this
release's CD adapter/API/template/static-selection changes and restart under
operator control. Preserve unrelated Tracker/ERR/settings work; do not use a
whole-worktree reset or delete the staged evidence to roll back.

Reproduction tools (reviewed repository code):

```bash
python3 app/crimson_desert/scripts/install_wiki_release.py SOURCE.zip NEW_RELEASE_DIRECTORY --expected-sha256 EXPECTED_DIGEST
python3 app/crimson_desert/scripts/build_wiki_index.py NEW_RELEASE_DIRECTORY
```

Both tools refuse an existing destination/projection. Future data revisions
require a separately validated new release pin and adapter acceptance; replacing
this immutable directory in place is unsupported.
