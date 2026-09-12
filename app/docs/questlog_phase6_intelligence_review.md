# QuestLog Phase 6  -  deterministic Intelligence proof

Status: Phase 6A and 6B implemented August 15, 2026. Phase 6C durable play-session
comparison was implemented August 21, 2026. The additive run-snapshot
schema is deployed. Service restart and browser/mobile smoke testing remain
before calling the member surfaces deployed. This is the deterministic Phase 6
foundation, not the full Intelligence product.

## Phase 6C  -  play session against play session

QuestLog now preserves one play sitting inside the longer run as its own
durable record. This completes the three-way separation required by the
product:

1. **Play session comparison** asks whether tonight went differently from the
   previous sitting inside the same run.
2. **Run comparison** asks whether one complete journey differs from another
   journey or the current live checkpoint.
3. **Build revision comparison** asks what changed between two saved setups and
   what play evidence was recorded while each revision was active.

The listener heartbeat and existing manual Start/Stop Session endpoints open
and close the new record automatically. Pause preserves the same play session;
it does not split a sitting. Ending a run also freezes its open play session.
No historical sessions are backfilled because reset counters alone cannot
prove where an old sitting began or ended.

The additive table is installed with:

```bash
python manage.py ensure_soulslike_play_sessions
```

Owner-only contracts:

```text
GET /api/v1/intelligence/soulslike/play-sessions/?run=RUN_TOKEN
GET /api/v1/intelligence/soulslike/play-sessions/compare/?left=ID&right=ID
```

The comparison response is `soulslike.play-session-comparison.v1`. It includes
tracked time, raw deaths, deaths per tracked hour, boss clears, recorded boss
survival, longest life, same-boss evidence, and immutable build revision
segments that overlap each sitting. Different-length sittings lead with the
normalized death rate. A same-boss rematch is labeled stronger evidence; two
sessions with at least ten tracked minutes are a useful trend; thinner data is
an early signal.

The service may report that performance changed after a revision. It does not
claim the revision caused the result. A sitting that crosses a build-save
boundary is explicitly labeled a mixed-build session.

## Product promise

QuestLog Intelligence helps a player understand how their gaming history is
changing. It begins with computed evidence, not generated conclusions.

QuestLog now keeps two comparison questions deliberately separate:

1. **Run comparison:** an ended run versus the current run, or one ended run
   versus another ended run.
2. **Build revision performance:** the performance recorded before and after a
   saved build revision inside the same run.

Both comparisons are owner-only and stay within the same Elden Ring mode:

- Elden Ring can be compared with Elden Ring;
- Elden Ring Reforged can be compared with Elden Ring Reforged;
- ER and ERR are not mixed;
- deleted, private-to-another-member, and unsupported-game runs are not
  comparison inputs;
- an active run is returned as a clearly labeled live checkpoint whose totals
  can still rise.

## Versioned contract

The owner-only endpoint is:

```text
GET /api/v1/intelligence/soulslike/runs/compare/?left=TOKEN&right=TOKEN
```

It returns `soulslike.run-comparison.v1` and orders the result chronologically
as `left=earlier` and `right=newer`, regardless of selection order.

The response contains:

- both normalized run records;
- deterministic metric deltas;
- meaningful bosses present in both run catalogs;
- build changes when historical snapshots prove what existed at run start;
- short deterministic takeaways generated from those metrics;
- definitions and provenance for inferred or incomplete telemetry.

This endpoint intentionally does not call an LLM. A later natural-language or
AI layer must consume this versioned result and cannot replace or contradict
it.

## Metrics in v1

Run-wide metrics:

- full tracked-run deaths;
- EldenTracker-reported play time;
- wall-clock journey duration;
- longest life and total survival time;
- tracked bosses defeated and total bosses in the run catalog;
- tracked boss completion percentage;
- boss-attributed and unattributed death-event counts;
- observed attempts across cleared bosses;
- average observed attempts per clear;
- items found and configured item total;
- hollow streak/time, resets, and undos.

For clarity, the run and revision calculations use `death_count` and
`lifetime_playtime_sec`. They do not use `session_death_count` or
`listener_session_sec`, because those are the resettable “this sitting” values
shown beside Start Session. The production smoke confirmed the active Radahn
baseline as 1,477 run deaths, 689,858 tracked lifetime seconds, and 29 boss
clears at the time of verification.

Boss comparison includes:

- stable boss identity;
- defeat state in each run;
- recorded deaths attributed to the boss;
- observed attempts;
- time from run start to recorded defeat when available.

Untouched catalog bosses are omitted from the comparison screen. This prevents
the full 236-row ER registry from obscuring the encounters the player actually
reached.

## Honest attempt and time language

The current tracker does not record the start and end of every boss attempt.
It records deaths attributed to bosses and successful boss defeat events.
Therefore:

```text
observed attempts = boss-attributed deaths + one successful clear
```

QuestLog labels this as **observed attempts**, not exact attempts. An attempt
that ended without a recorded death or clear is outside current telemetry.

Likewise, `defeated_at - run.started_at` is time to reach a recorded defeat,
not the duration of the boss fight. The API names it `time_to_defeat_seconds`
and does not present it as encounter duration.

## Build snapshot and revision provenance

For a linked ER/ERR build, run comparison uses immutable evidence captured at
run start. Build revision analysis additionally creates a new immutable segment
whenever that linked build is saved with changed stats, weapons, talismans,
fortunes, class, level, or other canonical build fields. It can show:

- build name and description;
- level and class;
- right-hand and left-hand primary weapon;
- two highest combat stats and the derived stat focus.

If no proven historical snapshot exists, the build comparison is unavailable.
QuestLog never substitutes the current build record and presents it as an old
run's loadout.

This matters for the six completed production ER runs that predate `build_id`
linkage: their run metrics are comparable, while their historical build panel
correctly explains that the old build details are unavailable. New linked runs
can use build history automatically.

## Member experience

Active and ended run cards and run detail pages now have a **Compare** action.
The dedicated comparison page:

1. asks the member to choose another compatible active or ended run;
2. presents earlier and newer run summaries;
3. leads with direct, human-readable calculated takeaways;
4. shows the measurable run-over-run table;
5. shows meaningful boss rematches;
6. shows proven build evolution or a clear missing-history explanation;
7. exposes the definitions behind the result.

The current takeaways are deterministic templates such as fewer/more deaths,
boss-progress change, the largest matched-boss improvement, and stat-focus
change. They are deliberately modest and cannot fabricate a conclusion.

## Phase 6B  -  longitudinal metrics

The second owner-only deterministic contract is:

```text
GET /api/v1/intelligence/soulslike/runs/trends/?game_mode=vanilla&window=10
```

It returns `soulslike.run-trends.v1` over the signed-in member's most recent 2
to 20 ER or ERR runs, including the current run as a live checkpoint. The
member dashboard is available at
`/soulslike/intelligence/` and computes:

- least-squares direction, first/latest change, average, range, and population
  standard deviation for deaths;
- direction and coverage for tracked time, boss clears, boss completion, and
  average observed attempts per clear;
- deaths per boss clear, boss clears per tracked hour, and observed attempts
  per major-boss clear (Great Enemy, Legend, Demigod, and God tiers);
- repeat-encounter appearances, clears, clear rate, best clear deaths, and
  first-to-latest comparable-clear death/time-to-reach changes;
- build cohorts grouped by the two highest combat stats in a proven run-start
  snapshot, including average deaths, bosses, pace, tracked time, and observed
  attempts;
- exact build-revision performance segments within runs, with independent
  death, tracked-time, boss-clear, and observed-attempt counter boundaries;
- adjacent in-run revision transitions that show recorded stat, class, level,
  and primary-weapon changes beside normalized deaths/hour, deaths/clear,
  observed-attempts/clear, and boss-clear pace without claiming the build
  caused the result;
- early Pearson associations between pinned offensive stats and deaths,
  deaths per clear, or boss-clear pace, only when at least three runs contain
  varying proven values; every result includes its sample size and is labeled
  as association rather than cause;
- missing offensive-stat fields remain missing and cannot manufacture a build
  archetype or correlation;
- explicit coverage for tracked time, boss-clear evidence, and build snapshots.

The small server-rendered death chart makes a multi-run direction materially
easier to read without loading a third-party analytics service. A trend
describes the selected window; it does not prove that a build caused the change
or call two data points a durable pattern.

### Build revision and run-progress separation

The dashboard does not treat a respec as a new run. If a member starts a Radahn
Fantasy run, struggles, and saves a Death Knight revision halfway through,
QuestLog closes the Radahn segment at that exact counter boundary and opens the
Death Knight segment while the same run remains active.

The revision comparison uses normalized rates because one revision may be used
far longer than another. It also discloses route, boss-scope, and difficulty
differences. QuestLog cannot call `defeated_at - run.started_at` fight duration;
exact boss-kill-time comparison remains unavailable until attempt start/end
telemetry exists.

The builder comparison also reports whether each selected revision was
actually used. A revision is marked used only when its linked run segment gains
tracked play time, a death, or a boss clear. The response includes tracked
time, deaths, clears, and the last observed use for each side. This prevents a
revision that was saved and replaced before the next play session from being
described vaguely as missing data. Any two used revisions can be compared by
their normalized rates; an adjacent in-run transition remains separately
identified when one exists.

Run comparison remains separate. It answers whether the current journey or a
later ended journey is progressing differently from an earlier ended run. That
separation prevents a halfway respec from being misrepresented as a fresh run.

## Immutable run-start build evidence

New website and desktop ER/ERR runs copy the current owned build into
`sl_run_build_snapshots` and open the first `sl_run_build_segments` row inside
the run-creation transaction. A changed build save closes the current segment
with its final counters and opens the next revision with those counters as its
baseline. Ending the run freezes the last segment.

This survives later renames, respecs, restores, and build-history retention.
The comparison service reads the pinned snapshot first and uses timestamp-
proven build history only as a compatibility fallback.

The additive production command completed August 15:

```bash
python manage.py ensure_soulslike_run_snapshots --backfill
```

The command also installed the additive revision-segment table. The conservative
backfill created zero snapshot rows, as expected: the six older
completed runs have no build ID and no historically provable association. No
current build data was substituted.

One active Reforged run predated the segment schema but still had an exact
linked-build ID and matching build name. It was seeded with:

```bash
python manage.py ensure_soulslike_run_snapshots --seed-active-current
```

That row is explicitly marked `active_rollout_baseline`. The member UI warns
that its first side was recovered from the matching active build at rollout and
was not immutably pinned at original run start. This exception preserves the
member's stated Radahn-to-Death-Knight test without weakening provenance for
future runs.

## Production telemetry check

The August 15 read-only production inventory found:

- 6 completed active-record Elden Ring runs;
- 6 of 6 with EldenTracker play time;
- 14 death events, 11 with boss attribution;
- 11 recorded boss defeats with defeat timestamps;
- 0 of the six older runs linked to a saved build ID.

A direct owner-scoped service smoke test over two real completed runs returned
the v1 schema, correct chronological ordering, normalized death metrics, boss
matches, and deterministic insight output without exposing another member's
runs.

The Phase 6B real-data smoke test returned `soulslike.run-trends.v1` over the
eligible two-run owner window and an improving recorded-death direction. It
correctly withheld repeat-boss and build-cohort conclusions because the window
does not contain enough overlapping/pinned evidence.

After the expanded metric pass, the same read-only production smoke serialized
all eight trend families, including major-boss effort, deaths per clear, and
boss-clear pace. It returned zero build cohorts and zero stat correlations for
the old two-run window, which is the intended behavior because those runs have
no pinned run-start build evidence.

The August 15 current-run smoke returned one active Reforged run, one revision
segment, one captured version, zero transitions before the respec, and an
`insufficient` conclusion. That is the correct pre-change state; saving the
Death Knight revision will close the Radahn segment and create the first
in-run transition.

The post-save production check now contains two immutable segments, two build
versions, and one transition in that same active Reforged run. The dashboard
surfaces **Journey against journey** and **Revision against revision** as two
separate choices at the top, and defaults to the member's active or latest
game mode when the URL does not specify one. The first transition proves the
weapon change, but it has no comparable performance metrics on both sides yet;
the conclusion therefore says the change was captured and asks the member to
keep playing instead of incorrectly calling the evidence mixed.

Run detail now preserves the build pathway as well as its metrics. When the
run owner opens the page, **Open Build** loads the linked account-owned build
in editable mode. A viewer of a public run sees **View Community Build** only
when the linked build itself is public; the server never emits a private build
share link. ER, Reforged, and NRFTW resolve through their canonical build
stores rather than matching only on the displayed build name.

The ER/ERR builder now exposes **Intelligence** directly beside **History** for the
owner of a saved build. This is the revision-to-revision doorway: it compares
two immutable versions of the same build without ending or replacing the run.
The side panel shows the saved name, description, level, class, RH1, LH1,
stat deltas, and every meaningful equipment/configuration change. It also
attaches only the performance segments recorded under those exact version
numbers. Until both sides have usable in-run evidence, it explicitly asks the
member to keep playing instead of implying that the respec helped or hurt.

The owner-only endpoint is versioned as
`soulslike.build-comparison.v1` at
`/api/v1/intelligence/soulslike/builds/<build_id>/compare/`. It does not expose
private history through a share token and it keeps build-revision comparison
separate from journey-to-journey comparison.

The main Intelligence dashboard now treats **Journey** and **Revision** as real
views rather than in-page anchor jumps. The selected view is carried through
game-mode and window updates. Revision cards use the saved build name and
primary weapon instead of exposing a snapshot fingerprint. Each in-run change
can expand both complete immutable setups: description, level, class, all eight
stats, six armament slots and their skills/affinities, armor, talismans, spells,
Spirit Ash, tears, and ERR fortunes/curios/runes.

Revision evidence now keeps its denominator visible: tracked time, deaths, and
boss clears on each side of the respec. Timestamped deaths and clears are also
attributed to the exact build segment. A boss is shown in the respec section
only when it has activity after the change, so old unrelated clears do not
flood the result. When a previously attempted boss is cleared after the respec,
the page shows deaths before, deaths after, and time from the revision boundary
to the clear. Empty evidence remains an explicit waiting state.

## Verification

- Python compilation passes for the service, views, and routes.
- The Django template loader compiles the comparison page.
- 50 focused Intelligence, build-history, and run-start tests pass after the
  revision-navigation and insufficient-evidence correction.
- The earlier broader 92-test expanded metric pass also passed, covering
  artwork, run sections, activation, desktop routes, and run-start integration.
- `git diff --check` passes.

## Phase 6A acceptance checklist

- [x] ER/ERR is the first deep comparison adapter.
- [x] The structured comparison contract is versioned.
- [x] Owner privacy is enforced; active runs are labeled live checkpoints.
- [x] Same-game/mode comparison is enforced.
- [x] Metrics and takeaways are deterministic.
- [x] Missing telemetry degrades visibly instead of being invented.
- [x] Historical build data requires timestamped snapshot provenance.
- [x] The member can enter comparison from active and ended runs.
- [x] Multi-run direction and consistency metrics are deterministic.
- [x] Repeat-boss results require meaningful evidence in multiple runs.
- [x] Build cohorts expose coverage and minimum sample size.
- [x] Progression pace and major-boss attempt metrics use disclosed formulas.
- [x] Stat/outcome associations require three proven varying snapshots, expose
      sample size, and never claim causation.
- [x] Saved build revisions create counter-bounded segments inside the same run.
- [x] Revision-to-revision metrics use normalized rates rather than raw totals.
- [x] Run comparison supports ended-to-current and ended-to-ended journeys.
- [x] Builder comparison supports saved revision-to-revision inspection.
- [x] Builder performance evidence is restricted to the exact selected versions.
- [x] New website and desktop runs pin an immutable build snapshot.
- [x] The additive run-snapshot and run-segment schemas are installed.
- [ ] Restart the QuestLog service and browser-smoke the selector, comparison,
      API error states, and mobile layout.

## Next Phase 6 slices

### Phase 6D  -  automatic post-session debrief (implemented August 30, 2026)

QuestLog now turns the newest two play sessions inside a run into one compact,
deterministic takeaway on the run page. The debrief prefers evidence in this
order: a same-boss clear, fewer or greater deaths against the same boss,
normalized deaths per tracked hour, boss-clear progress, then survival. It does
not hide missing data or claim that a build caused a result.

The existing play-session history API now includes an additive
`latest_debrief` object under the versioned
`soulslike.play-session-debrief.v1` contract. The full session comparison page
shows the same conclusion and the metrics behind it, so the compact card never
becomes an unexplained score.

This closes the presentation gap between recording useful evidence and making
that evidence visible immediately after a member plays.

### Phase 6E  -  boss-wall intelligence (implemented August 30, 2026)

The owner-only `soulslike.boss-wall.v1` contract now answers which encounter is
creating pressure inside one run. It combines boss-keyed deaths, observed
attempts, clear timestamps, durable play sessions, survival evidence, current
focus, and immutable build-revision segments.

An encounter becomes a measured wall when it remains uncleared after either
five boss-attributed deaths or three deaths spread across two play sessions.
The UI separately labels learning, pressure, a wall, a major wall, and a
breakthrough. Evidence strength is visible and missing session history is never
silently converted into zero.

Member surfaces:

- `GET /api/v1/intelligence/soulslike/boss-walls/?run=RUN_TOKEN`
- `/soulslike/intelligence/boss-walls/RUN_TOKEN/`
- `Boss Walls` on the owned run page
- `Boss walls` from the main Intelligence navigation

The portable adapter requirements are recorded in
`app/docs/questlog_soulslike_intelligence_adapter.md`. Future SoulsLike games
must adapt their telemetry to the shared evidence vocabulary rather than copy
the ER/ERR analysis.

NRFTW is the first proof of that portability. Its shared journey/session/boss
records now feed the same comparison and wall contracts, while its
`sl_builds_v2` revisions receive immutable run-start snapshots and in-run
performance boundaries. Realm progression intentionally remains outside a run;
its private-by-default contract is documented in
`app/docs/questlog_nrftw_realm_intelligence_plan.md`.

The owner dashboard now selects Elden Ring, Elden Ring Reforged, or No Rest for
the Wicked. NRFTW retains its `early_access` ruleset, Focus attribute, and
version-pinned loadout details throughout journey and revision comparisons.

Phase 6A and 6B now cover one-to-one comparison, multi-run direction, progression
pace, repeat-boss timing, build cohorts, and cautious early correlations.
Continue in this order:

1. Add a member-controlled natural-language explanation/query layer that reads
   the deterministic contract, cites which metrics support its response, and
   says when the data cannot answer.
2. Define which deep analyses belong in QuestLog+ without charging members to
   see, export, correct, or delete their underlying history.
3. Add another game adapter only after the ER/ERR contract and missing-data
   behavior have proven stable.
