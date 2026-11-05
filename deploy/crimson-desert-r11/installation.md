# Crimson Desert R11 player-wiki correction

Date: 2026-11-04. Patch2.04.04 / executable1.0.0.3479 / player revisionr11.

## Installation evidence

- Supplied ZIP checksum sidecar verified with `sha256sum -c`.
- All12,903 manifest artifacts verified for size/SHA256; supplied JSONL counts
  verified. Repository-owned staging code was reviewed/extended for R11; no
  unreviewed script or patch from inside the archive was executed.
- New immutable source/media root:
  `/mnt/gamestoreage1/modding/crimsondesertmods/questlog-releases/3479-r11`.
- Full archive and original3,565 equipment rows preserved. R10 remains intact.
- R11 media collected under
  `/static/questlog_web/crimson_desert/1_0_0_3479_r11/`.
- No SQL schema/data changes, saved-build/Journey writes, credential operations,
  Git commit/push or production restart performed.

ZIP SHA256:
`58d612f84aa617f88bdcfaa7774121cec4a6400a87469ba166391973cbacc4d5`

Manifest SHA256:
`ecc4cf975997da708fbf8e6b344a24fdffa76143c9eaa151939f2c5258527080`

Receipt: `<root>/installation.json`. Indexed diagnostic metadata:
`<root>/runtime/metadata.json`.

## Corrected boundaries

Normal browsing, details, builder catalog, generic game search and Alfador item
analysis use the verified player feed and identity map exclusively:1,661 total,
639 armor,1,460 base and201 DLC. Kark2111117, Andre, Ernst and all1,891 excluded
source entries do not fall back through old URLs or named item analysis.

The public Source and acquisition evidence component is removed, not collapsed.
No package/variant IDs, provenance, source roles, decoder messages or unnamed
passive-link counts are printed as item content. Public source-table pages are
not a substitute for reviewed player projections and have been removed.

Mask1000806 keeps its description/shops and builder action but no empty combat,
enhancement or comparison UI. All four presentation flags are honored by cards,
details and builder/modal paths. Normal armor retains positive Defense and
nonempty upgrades. Prices say Base value, not invented fees or merchant offers.
Visione remains one item with related memory titles; variant choices remain.

Local browser drafts have a new R11 key. Previous drafts are retained/copied,
but stale embedded R10 item objects are discarded and refreshed through the
player lookup. Excluded selections are marked unavailable while keeping IDs;
they are not deleted or rendered using raw records. Historical account-build
reads also preserve unavailable selections without crashing. Strict saves still
require valid player equipment. Internal tier-name compatibility preserves old
saved ordinals without reintroducing raw stat values into display cards.

Existing Corvus scopes/owner checks remain. Source archive endpoints now also
require the authenticated owner's administrator status and explicit discovery
via `manifest/?include_source=1`. Default manifests advertise player domains;
non-admin source requests return403. No client-supplied owner/admin value grants
archive access. Full source records remain retrievable through bounded parts by
authorized diagnostic tools; normal recommendation lookup never falls back.

## Validation and activation

111 focused tests passed using an isolated in-memory test cache before the final
handoff check. Coverage includes all1,891 exclusions, old source URL denial,
Mask/positive-Defense HTML, flags overriding nonempty data, player/source API
separation, identity aliases, preserved source archive, partial historical
builds, archive authorization, Tracker and ERR regression checks.

Real Django templates for Mask, Visione, armor list and builder rendered200;
inline JavaScript passed Node syntax checks. This is not a claim of a real
Desktop/browser end-to-end test or authenticated live production acceptance.

Operator activation after reviewing this candidate:

```bash
sudo systemctl restart casualheroes
```

Restart discards process-local R10 catalog/template caches. Dynamic player pages
and catalog responses are no-store; the new asset namespace and revisioned
catalog requests prevent R10 browser response reuse. Do not flush unrelated
session/global caches or delete old releases to perform this activation.

After restart verify public routes and authenticated Alfador discovery:

- Armor list:200; Kark/Andre/Ernst absent.
- `/soulslike/database/crimson-desert/armor/2111117/`:404.
- `/api/soulslike/crimson-desert/builder/catalog/?id=2111117`:404.
- Mask armor1000806:200; shops/description visible, no empty stat sections.
- Visione14510:one player item; old memory alias4334 resolves to it.
- A normal body armor:positive Defense and useful upgrades.
- Authenticated Corvus manifest:revisionr11, catalog_role player_equipment,
  equipment1661 and armor639; ordinary item responses contain no backend dump.
- Default archive discovery absent; non-admin raw domain403; authorized admin
  explicit archive access still works. Never print tokens in test receipts.

R10 live behavior must not be described as fixed until those post-restart checks
pass. Alfador must invalidate caches by revision/manifest digest, not executable
version alone: R10 and R11 both use1.0.0.3479.

Controller handoff: `app/docs/crimson_desert_alfador_api.md`. No Server B source
was accessed or modified.

## Player entity API and navigation extension

The repository now builds a compact player text/relationship projection offline:

```bash
chwebsiteprj/bin/python manage.py build_crimson_desert_player_entities
```

Run from `/srv/ch-webserver` before the operator-controlled service restart.
Output is `app/runtime_data/crimson-desert-r11-player-entities.json` (generated,
not committed); promotion is atomic. It is pinned to the R11 manifest digest and
projection version, and the reader fails closed on a mismatch. It never parses
the full decoder corpus in a web request, touches SQL, issues credentials, or
changes the original release. Repeat the projection build after a reviewed
source-release/adapter update; do not reuse this R11 projection with new data.

New ordinary read-scoped domains: quests, missions, npcs, knowledge, stages,
skills, bosses, world and packs. All screenshot categories now have a player
catalog API. Raw domains remain separately admin-only. Boss entries are authored
encounter missions, not verified combat profiles. Skill text resolves through
explicit Knowledge links. No cross-package identity guessing is performed.

Category and detail templates have linked hierarchy breadcrumbs and related
entry links. No new static assets were introduced, so this extension does not
require a new collectstatic run; R11's already-collected icons remain unchanged.

After restart, verify every category list/detail returns200, breadcrumbs link
back through the hierarchy, and authenticated non-admin discovery/search returns
the new categories. Source archive requests must remain403 for non-admin callers.
No production restart is performed by the projection build.

Extension validation: 210 combined Crimson Desert, Corvus, Tracker, QuestLink,
ER/ERR and desktop-route tests passed using an isolated test cache. Local cold
manifest generation measured0.805s; a bounded mission search measured0.039s.
These are local checks, not production load-test or live authenticated evidence.
The generated player entity projection is present on Server A. Operator restart
and post-restart live verification remain pending. Source files are not committed
or pushed as part of this extension.

## Rollback and reproduction

Preserve R10 and all historical data. Reverse only the R11 player-reader,
presentation, archive-access and revision-selection changes if rollback is
needed, then restart under operator control. Do not reset the shared worktree
or undo unrelated ERR/Tracker/settings changes.

Reviewed repository staging/index tools can reproduce the installation into
NEW directories (with the exact supplied checksum):

```bash
python3 app/crimson_desert/scripts/install_wiki_release.py SOURCE.zip NEW_RELEASE_ROOT --revision r11 --expected-sha256 EXPECTED_SHA256
python3 app/crimson_desert/scripts/build_wiki_index.py NEW_RELEASE_ROOT
```

The complete source hierarchy/media is retained by this installer. It does not
select a release, execute supplied consumer tools, restart services or touch SQL.
