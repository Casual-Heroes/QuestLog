# Warden platform observers, phase 5

## Status

The first deterministic platform-observer runtime is implemented in code and
disabled by default. This phase does not activate production capture, install
schema, call an AI model, send alerts, or authorize automated action.

## First observer lanes

The initial release contains three separate observers:

1. Traffic Intelligence Observer reads only the traffic event view.
2. Security Investigator Observer reads only the security event view.
3. Reliability Observer reads only the reliability event view.

Each observer has a unique identity. A requested lane maps to one fixed SQL
view in code. Arbitrary table names, event prefixes, and cross-lane queries are
not accepted.

## Event-triggered behavior

The observers do not poll and are not scheduled. After an approved event is
persisted, only a rule-relevant event may trigger the observer assigned to that
same lane. Normal product requests do not awaken unrelated observers.

Normal route-volume capture has a separate
`WARDEN_TRAFFIC_CAPTURE_PERCENT` control from 0 through 100. It defaults to 0,
so enabling observability does not silently create a high-volume traffic feed.
Sampled route events omit account, network, and session identifiers. Server
errors remain anomaly events regardless of this route-volume sample.

The observer reads event metadata only:

- event ID
- reviewed event type
- observation time
- pseudonymous actor or subject reference
- request ID

It cannot read event attributes, request or response bodies, credentials,
cookies, raw IP addresses, sessions, user content, or another lane's view.

## Review cases

A reviewed deterministic threshold can create an immutable review case. The
case records its observer, lane, rule, severity, evidence digest, bounded event
references, and the fact that a human decision is required. An open-key record
prevents the same rule and pseudonymous group from creating repeated open cases.

The initial state is always `open`. Observer SQL contains no update or delete
operation. The observer cannot acknowledge, dismiss, resolve, block, suspend,
restart, revoke, grant, publish, or delete anything.

The private Operations Center shows case metadata but exposes no case action
controls in this phase.

## Activation gates

Case creation requires both:

```text
WARDEN_OBSERVABILITY_CAPTURE_ENABLED=true
WARDEN_PLATFORM_OBSERVERS_AVAILABLE=true
WARDEN_TRAFFIC_CAPTURE_PERCENT=0
WARDEN_STAGING_PLATFORM_MONITORING_APPROVED=true  # staging only
```

Capture also requires the reviewed environment name, Warden schema, and a
protected HMAC privacy key. The observer flag alone performs no work. Server
restart alone performs no work. Product-agent flags and role execution remain
independent and false.

Before any staging activation:

1. Install `warden-control-plane-v3` in the isolated Warden database.
2. Keep AI provider credentials blank.
3. Grant each future observer identity access only to its named event view and
   review-case insert path.
4. Run dry checks with `run_warden_platform_observer --lane <lane> --dry-run`.
5. Confirm cross-lane, missing-subject, duplicate-case, and no-action tests.
6. Enable capture and observers only as a separately reviewed change.

## Synthetic staging acceptance

After staging isolation and the v3 schema are verified, the guarded
`seed_warden_staging_observations` command may be used with the exact
confirmation `SYNTHETIC-STAGING-ONLY`. It writes the minimum catalog-approved
fake event set for each initial lane, then runs that lane's observer in dry-run
mode inside the same transaction. A missing candidate rolls back the command.

The fixtures use the source `system.staging-fixture`, contain no production
identifier or content, and use normal lane retention. The command never turns
on platform-observer availability, creates a review case, calls AI, or executes
an action. Its temporary capture override exists only inside that management
process and is restored on every exit.

Production activation requires a later explicit owner decision after staging
evidence, retention, database grants, capacity, alert routing, and rollback are
reviewed.

## Zero-token staging monitoring

The protected `set-questlog-staging-monitoring` operator command may activate
or disable deterministic monitoring after synthetic acceptance. Activation
requires the exact confirmation `ENABLE-ZERO-TOKEN-STAGING-MONITORING` and
atomically enables capture, observer availability, and the staging approval
gate. Disablement requires `DISABLE-STAGING-MONITORING` and turns all three off.

The command refuses activation unless the environment is staging, the privacy
key exists, routine traffic sampling is zero, the AI provider key is blank,
and user agents, access enforcement, and role execution are disabled. It
restarts only the staging service, validates database isolation, and restores
the previous protected environment if activation fails. This monitoring path
uses deterministic Python and SQL only and therefore consumes no AI tokens.
