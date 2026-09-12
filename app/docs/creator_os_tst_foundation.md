# CreatorOS TST foundation

CreatorOS is a private TEST-only operating system for turning a creator's real
gaming journey into connected, reusable content. It is not a public production
feature and must not be promoted until the product owner explicitly approves it.

## Product root

The journey is the root of the creator story:

`journey -> play session -> build revision -> stream/recording -> moment -> project -> publication`

QuestLog's existing journey, play-session, boss evidence, and immutable build
history remain authoritative. CreatorOS stores references to that evidence. It
does not fork or rewrite gameplay history.

Manual markers mean creator intent ("this matters"). Listener telemetry means
game context ("what happened"). A VOD means content context ("what viewers can
see and hear"). These sources complement one another and must not be treated as
interchangeable evidence.

## Access boundary

All of the following must be true:

1. `settings.IS_NON_PRODUCTION` is true.
2. `CREATOR_OS_ENABLED` is true.
3. The signed-in QuestLog user is an administrator or appears in
   `CREATOR_OS_ALLOWLIST`.

The non-production condition is enforced inside the route/API guard. A
production environment cannot expose CreatorOS merely by setting the feature
flag. Navigation visibility is convenience, not the security boundary.

External marker capture is token-only, requires the
`creator:marker:write` scope, and requires an idempotency key. Browser marker
capture uses QuestLog login plus CSRF protection.

## Foundation tables

- `creator_streams`: planned or actual stream/recording workspace; optionally
  points to an owned journey and one play session.
- `creator_markers`: timestamped creator intent with absolute client time,
  relative stream offset, server receipt time, capture source, and stable source
  event ID.
- `creator_inbox_items`: review state for captured moments.
- `creator_projects`: format-independent content work and creator intent fields.
- `creator_project_sources`: many-to-many evidence links. One moment may support
  several outputs and one project may use several moments.
- `creator_publications`: where completed work was published; metrics remain a
  later, append-only history rather than overwriting the creative record.

Every lookup and write is owner-scoped. Submitted user IDs are never trusted.

## First real TST proving ground

The initial workspace is linked to the existing **Flamelost Radahn  -  Madness**
Elden Ring Reforged journey and its latest listener-recorded play session. Test
moments should be captured through the product rather than inserted as invented
history.

## Delivery sequence

1. Foundation: dashboard, journey/session selection, moment capture, inbox,
   project conversion.
2. Session review: unified creator timeline containing manual markers, boss
   attempts/clears, deaths, and build transitions.
3. Creator compass: values, voice, audience, content pillars, sustainable pace,
   and a living playbook grounded in completed work.
4. Story workshop: group moments into a narrative, identify the promise and
   viewer payoff, and plan long-form/short-form derivatives.
5. Production workflow: editing checklist, asset dependencies, titles,
   thumbnails, scheduling, and platform-specific packaging.
6. Intelligence: recommendations based on the creator's own acceptance,
   completion, publication, and performance history. No invented certainty.
7. Paid capabilities only after the free workflow has proven durable value:
   transcription, automation, advanced analytics, collaboration, publishing
   assistance, and increased history/storage.

CreatorOS should orchestrate specialized tools rather than trying to replace
OBS, Meld, Stream Deck, Premiere, DaVinci Resolve, Canva, or platform studios.
