# Server A response: full Tracker release evidence

Reviewed November 7, 2026, America/New_York. Non-secret handoff for the Desktop
developer. Public production discovery and local source/data inspection only;
no private player records, credentials, database writes, grant registration or
production reload. This is a partial evidence receipt, not full-release sign-off.

## 1. Verified public production discovery

Base origin: `https://questlog.casual-heroes.com`.

| GET route | Observed result |
| --- | --- |
| `/api/soulslike/data/manifest/` | 200; API/schema/calculation contract 1 |
| `/api/v1/alfador-tracker/editor-manifest/` | 200; enabled; build-write registered; new explicit consent required |
| `/api/v1/alfador-tracker/openapi/` | 200; OpenAPI document version 1.3.0; 21 paths |
| `/api/v1/alfador-tracker/repair-manifest/` | 200; enabled; `missing_curio_effect_index`; explicit repair; no automatic changes |
| `/api/v1/alfador-tracker/journey-manifest/` | 200; enabled; lifecycle registered; ER/ERR End/Reopen only |
| `/api/v1/alfador-tracker/game-data-manifest/` | 404; new source implementation is not publicly available at this route |
| `/api/v1/alfador-tracker/binding-manifest/` | 404; no live migration capability established |

The current live independent API does not advertise Journey creation/progress/
deaths/collection writes, build create/delete/history/restore or binding writes.
Read-only progress in the new source implementation is not authorization to sync.
Never enable proposed writes from a design file or substitute Core credentials.
Account/overlay-theme synchronization remains removed from this request.

### Existing exact contract and synthetic fixtures

Send these repository files with this document:

- `app/alfador_tracker/openapi.json` — independent contract; reconcile with the
  live OpenAPI response before generating a client.
- `deploy/alfador-tracker/examples/editor-er.json` — synthetic ER editor, 1.17.3.
- `deploy/alfador-tracker/examples/editor-err.json` — synthetic ERR editor, 2.3.8.1.
- `deploy/alfador-tracker/build-editor-handoff.md` — editor/picker/icon contract;
  its original 1.1.0 heading describes that extension, not today's overall API.
- `deploy/alfador-tracker/legacy-build-repair-handoff.md` — explicit Curio repair.
- `deploy/alfador-tracker/journey-lifecycle-handoff.md` — manual End/Reopen.
- `deploy/alfador-tracker/saved-build-hydration-fix.md` — legacy/current identity
  resolution and preservation rules, not permission to normalize saved builds.
- `deploy/game-data-api/server-a-handoff.md` — newer all-game source candidate;
  its native capability route currently returns 404 in production.

`remaining-independent-contracts.md` and its expansion fixtures are explicitly
proposed. They are not implemented/live acceptance receipts. They include old
theme proposals; those do not reinstate removed theme synchronization.

Existing editor responses bind game, game_data_version, full build, hydration
items and revision. Save uses the complete build and expected_revision. Picker
selection_value is opaque and category/game-qualified. No guessing an occupied
unresolved slot into an empty one. A changed revision must fail rather than
overwrite; ambiguous responses require reconciliation, not blind retry.

Independent client/audience, PKCE, actual granted scopes, truthful application
version and protocol 1 remain mandatory. Read and write consent remain separate.
These are manual Desktop permissions, not AI proposal/approval authority.

## 2. Public data identity and calculation path

The live manifest supplies approved fixed-origin content-addressed download URLs,
byte counts, SHA256/revision, schema version and polling instructions. Read those
values afresh; do not hardcode this dated receipt into the application.

| Dataset | Version | Bytes | SHA256/revision observed |
| --- | --- | ---: | --- |
| vanilla_calculations | 1.17.3 | 2819982 | `6e233291849c765dc3de49229debe1219405e621ccd484d4da48c5891ba004b1` |
| err_calculations | 2.3.8.1 | 6013856 | `5e2073d75d926f4da9b77e3cf6e8a676633f38b5d91515e0f62b88e6c7063f65` |
| bosses_vanilla | Registry dataset; no release version advertised here | 36018 | `3bbefed7df89a7ab44bf77676860b8b5e3e1070c6d5ab4dd77d3674006d011d2` |
| bosses_err | Registry dataset; no release version advertised here | 38677 | `5afed1ecb34e939b3310bf3f3ad4b4bb4dac894dec84e167b3bf74c5abec5d14` |
| err_maps | 2.3.2.2 | 20040713 | `af2d5bd83b99e89e000a6ea4cd74c90de3f395fa887441230acc687b4be7dfd0` |

Important outstanding defect: the manifest still selects an old ERR map bundle
while its calculation bundle is 2.3.8.1. Source points err_maps at
`err_map_entities_v2_3_2_2.json`. Do not represent that as a consistent current
release or silently relabel it. Repair/revalidation of this dataset selection
requires separate implementation and tests.

The public manifest already provides live catalog URLs for ER/ERR weapons,
armor, talismans, classes, spells, spirit ashes and Tears, plus ERR affinities,
Ashes/skills, Enkindlings, Fortunes, Curios and Runeforging. These unversioned live
resources are not automatically a single immutable catalog snapshot.

Current available calculation path: integrity-checked public JSON data plus a
reviewed deterministic local implementation. JSON availability alone does not
prove Desktop calculator parity. Public developer references are discoverable
from the manifest; never auto-execute downloaded code. The newer independent
server-calculation path has source contracts, but its discovery route is not live
in this check. Do not use Core/Corvus as a fallback.

The source examples/calculation contracts are not a completed set of synthetic
expected results for all requested mechanics. Outstanding evidence includes
Desktop-vs-site parity across effects and boss/status behavior, stale/version
failures and release changes during pagination/edit/save. Those remain release
gates, not inferred successes.

## 3. Icons and identity

Existing synthetic editor examples contain resolved same-origin raster icon URLs
and explicit null art. Reuse only supplied paths; do not synthesize URLs from old
IDs. Keep icon caches isolated by game/data version. Credential-free bounded
same-origin raster fetches, no redirects/SVG/HTML and no Core credential forwarding
remain the client boundary. A null icon must remain a missing-art state.

No authenticated live picker/editor or complete art-coverage inventory was fetched
in this review. The examples do not prove all production selections/art resolve.
The explicit release-switch/pagination/save acceptance fixtures requested by
Desktop are not established by these two editor examples.

## 4. Binding and expanded writes

Migration is not ready: no live binding manifest, no new owner-proof acceptance
receipt. Never match by character name or equate a 16-hex legacy local hash with
the newer 64-hex Desktop lock. Browser confirmation alone is not proof of an
otherwise unverifiable historical binding. Preserve old locks and keep linking
disabled until exact proof or a separately approved recovery workflow exists.

Expanded Journey/build writes remain proposed. They need explicit registration,
scope storage/dependency checks, partial consent, conflict/idempotency handling,
transactional revoke-before-commit, release/binding revisions and acceptance on
disposable fixtures. This handoff does not activate any of those paths.

## 5. Logging verification and remaining acceptance

Both previously skipped isolated logging integration tests were explicitly run
with `QUESTLOG_TEST_NGINX_LOGGING=1` and passed during this review. They start
temporary local processes/sockets and do not reload production nginx/Gunicorn.
This is not a new verification of effective production sinks.

The flag is a one-command test opt-in, not a production .env or systemd setting:

```bash
cd /srv/ch-webserver
QUESTLOG_TEST_NGINX_LOGGING=1 PYTHONPYCACHEPREFIX=/tmp/questlog-pycache \
  chwebsiteprj/bin/python -m unittest \
  app.alfador_tracker.test_error_logging.NginxIntegrationTests -v
```

Do not run this command with sudo. Tests use synthetic values, disposable nginx
and ephemeral ports. This review needed execution outside the agent sandbox,
which denies socket binding; that sandbox error was not a production defect.

Next gates: fix the ERR map release mismatch; complete exact parity/release-race
fixtures and art evidence; deliberately deploy/verify the independent calculation
candidate; resolve binding proof/recovery; implement and independently approve
expanded writes. Until then, ship only the verified capability subset and local
features that do not depend on those missing server operations.

## Appendix: Vins review, not ER/ERR capability parity

Compared the three supplied ERV 1.9.1 archives against the installed pinned
release and current adapters. No source data, player data or application code
was changed. Counts below are installed/source inspection, not live UI receipts.

| Area | Evidence and current gap |
| --- | --- |
| Player catalogs | All supplied 464 weapons, 620 armor, 127 talismans, 1743 goods, 185 Ashes and 366 NPC/dialogue records are installed. Presence is not complete UI/calculation integration. |
| Classes | Site archive contains binary CharaInitParam and BaseChrSelectMenuParam. No decoded class catalog/category or builder selection exists. Names, stats, levels and loadouts still need verified joins. |
| Boss identities | All 257 publishable records are installed. Archive has 263 entities total; six are explicitly runtime/stale and not publishable. Do not expose six unsupported records to make a larger count. |
| Boss combat | 166 installed bosses reference phase contracts; 91 do not. Current adapter returns decoded base combat for only 50 bosses (78 phase rows including repeated references), leaving 207 without such output. These are boss-record counts, not unique source-phase counts. |
| Source phase resolution | Archive contains 138 encounter contracts, 177 phases: 54 resolved, three resolved player-style, 120 requires_proxy_resolution. The latter lack npc_param_id/cells. Resolve effective entities/events/raw regulation before claiming statistics; do not guess. |
| Rich encounter evidence | Effects appear in 61 source encounter contracts, transitions in 13. Health-flow/presentation models, conditions and effects exist but the current phase adapter reduces output to base stats and effect counts. No complete Vins effective boss-matchup engine is exposed. |
| Magic | Calculator supplement contains 320 decoded Magic rows, but no separate Magic browsing category or complete spell/catalyst workflow is connected. Row counts are not a verified count of player-usable spells. |
| Weapon affinities/status | Catalog adapter advertises Standard only and sets native_status_verified=False with empty innate statuses. That is incomplete integration, not proof Vins lacks other affinities or status effects. Verify supplied relationships before adding support. |
| Builder | Equipment workspace calculates weapon AR/casting values and basic armor totals/weight, but has no class selection or complete full-build/conditional/boss simulation. Visual template reuse does not establish ER/ERR feature parity. |

Priorities: decode classes; close resolvable boss identity/profile joins; retain
and expose verified encounter models/effects; connect Magic, status and verified
affinity data; validate one consistent Vins-only calculator/UI/API contract.
Only after that inventory should an exporter be asked for a narrowly defined
missing-evidence supplement. Raw files already supplied should not be requested
again, and ER/ERR values must never silently fill Vins gaps.

## Subsequent implementation receipt — source candidate, November 7

The review tables above record the initial findings, not the final candidate.
The authorized follow-up has now implemented these corrections:

- Vins class decoding and 15 resolved starting-class records, Magic/Tear/Spirit
  and affinity references, real affinity/status calculations and rich encounter
  evidence, without ER/ERR row-value fallback.
- All 257 published bosses now have base NPC profiles; all linked contract
  NPC-profile joins resolve after exact actor and unique source-entity matching.
  Final effective encounter simulation remains explicitly unsupported.
- Only class localization still needs additional supplied text evidence. See
  `../elden-ring-vins/coverage-1.9.1.json` for exact text IDs and current counts,
  and `../elden-ring-vins/coverage-repair-1.9.1.md` for the full receipt.
- The ERR maps source candidate is repaired as schema 2, normalized atlas and
  actual acquisition records, with explicit mixed-source/geometry provenance.
  It is not the old raw graph with a new label. The reference JSON cache now
  validates this exact new schema; Desktop's actual renderer still needs support.
- The single new Vins static asset was collected and checked over public HTTPS:
  HTTP 200 and matching SHA256. No unrelated assets or services were changed.

Production Python/template reload and authenticated acceptance remain pending.
The earlier live 404 receipts for independent all-game/binding capabilities were
not changed into deployment claims by these source fixes. No grant registration,
credential issuance, migration write, commit or service restart was performed.
