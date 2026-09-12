# QuestLog SoulsLike Intelligence adapter contract

Status: ER/ERR reference implementation; first NRFTW adapter added August 30, 2026.

## What is reusable

Boss-wall detection, play-session comparison, run comparison, build-revision
evidence, confidence labels, and any later explanation layer must consume
canonical QuestLog evidence. They must not know how a particular game process,
mod, save file, or desktop listener produced that evidence.

The reusable analytics layer needs these concepts:

1. A durable journey/run ID with game and ruleset identifiers.
2. Durable play-session boundaries inside the journey.
3. A stable encounter key, display name, region, and optional tier.
4. Timestamped encounter focus, death, and clear events.
5. Optional survival duration for each recorded death.
6. Immutable build/loadout snapshots and timestamped revision boundaries.
7. Source and tracking-health fields so missing telemetry is visible.

`soulslike.boss-wall.v1` is the first game-neutral interpretation contract.
The ER/ERR loader adapts existing `sl_*` evidence into it; future games should
add loaders, not duplicate its wall or confidence rules.

## Required event vocabulary

| Event | Required fields | Why it matters |
| --- | --- | --- |
| `run.started` | run, user, game, ruleset, timestamp | Creates the journey boundary. |
| `session.started` | run, session, source, timestamp | Separates one sitting from the whole run. |
| `session.ended` | session, timestamp, tracking health | Makes rates and comparisons trustworthy. |
| `encounter.focused` | run, encounter key, timestamp | Attributes later deaths to the intended boss. |
| `player.died` | run, session, timestamp, optional encounter and survival | Supplies pressure and survival evidence. |
| `encounter.cleared` | run, session, encounter key, timestamp | Records the breakthrough. |
| `build.revised` | run, build, revision, timestamp, immutable payload | Splits evidence before and after a change. |

Manual tracking may emit the same events. QuestLog must mark its source and
must never claim it observed attempts that the member did not record.

## Adapter difficulty

### Low-to-moderate

Use this when a game exposes reliable local telemetry, logs, save-state changes,
or a supported mod API. The adapter maps game identifiers and events into the
canonical vocabulary. The analytics and UI remain unchanged.

### Moderate

Use this when QuestLog can identify play sessions automatically but boss focus,
deaths, clears, or builds need member confirmation. The same analysis works,
but evidence coverage and confidence will grow more slowly.

### High or intentionally limited

Use this when the game exposes no safe local signal and cannot be modded. The
feature can still run from manual focus/death/clear controls, but QuestLog must
present it as member-recorded evidence rather than automatic telemetry.

## New-game acceptance checklist

- Stable game and ruleset ID chosen; display names are not identifiers.
- Encounter keys survive localization and duplicate boss names.
- Session start, pause/resume, and end behavior is idempotent.
- Death and clear events carry timestamps and source metadata.
- Unfocused deaths remain unattributed instead of being guessed.
- Build revisions are immutable and never start a new journey automatically.
- Adapter fixtures prove duplicate delivery does not duplicate evidence.
- Missing data lowers confidence instead of becoming zero.
- The generic `soulslike.boss-wall.v1` contract passes unchanged.
- Real-game smoke test covers focus, deaths, a build change, a clear, and restart recovery.

## Rollout order

1. Use the new ERR run to harden the contract with real play.
2. Keep Elden Ring and ERR on the same engine but separate ruleset adapters.
3. Select the next game based on telemetry feasibility, not marketing value.
4. Build one adapter and require the unchanged contract/tests to pass.
5. Add natural-language explanation only after deterministic evidence is stable.

## NRFTW adapter status

NRFTW now uses the unchanged run, play-session, and boss-wall contracts. New
linked runs pin an immutable `sl_builds_v2` revision, and later saves create
counter-bounded in-run segments. NRFTW remains a manual/connected-tracker
adapter: source coverage must stay visible, and realm state is a separate
private container described in
`app/docs/questlog_nrftw_realm_intelligence_plan.md`.

The shared longitudinal dashboard also exposes NRFTW as a separate
`early_access` scope. Its Focus attribute and version-pinned weapons, offhands,
armor, and rings stay in NRFTW language instead of being translated into Elden
Ring fields.
