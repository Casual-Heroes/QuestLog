# QuestLog ExternalIdentity migration plan

This plan normalizes provider identity without replacing working authentication in one release.

## Target model

### `ExternalIdentity`

One row represents one external provider identity attached to one canonical QuestLog user.

| Field | Purpose |
|---|---|
| `id` | Internal key |
| `user_id` | Canonical QuestLog / `WebUser` owner |
| `provider` | Stable active key: `steam`, `discord`, `fluxer`, `twitch`, `youtube`, `kick`; legacy `matrix` values may be retained only for archive recovery |
| `provider_subject_id` | Provider's immutable user or channel ID |
| `display_name` | Last verified provider display name |
| `profile_url`, `avatar_url` | Non-secret provider presentation data |
| `kind` | `gaming`, `community`, or `creator` |
| `status` | `connected`, `needs_reauth`, `revoked`, `disconnected`, or `error` |
| `can_authenticate` | Whether this provider may start a QuestLog session |
| `connected_at` | Initial connection time |
| `last_verified_at` | Last successful identity verification |
| `last_synced_at` | Last successful provider-data sync |
| `revoked_at` | Local/provider revocation time |
| `metadata_json` | Provider-specific, non-secret cached metadata with a documented schema |

Constraints:

- unique active identity by `(provider, provider_subject_id)`;
- initially one active identity per `(user_id, provider)`;
- provider subject IDs are immutable after creation;
- an external identity never replaces the QuestLog username or user ID.

### `ExternalCredential`

Credentials are separated from identity metadata so ordinary profile reads never load secrets.

| Field | Purpose |
|---|---|
| `external_identity_id` | One-to-one owner |
| `access_token_enc`, `refresh_token_enc` | Encrypted credentials |
| `token_type` | Usually Bearer |
| `expires_at` | Access-token expiration |
| `provider_scopes_json` | Exact provider scopes granted to this credential |
| `rotated_at` | Last successful refresh/rotation |
| `encryption_key_version` | Supports future key rotation |

Credential fields must never be placed in a template context, ordinary application logs, analytics events, or user data previews. Account export may describe that a credential exists without exporting the secret.

### `ExternalIdentityEvent`

Append-only operational record for `connected`, `verified`, `refreshed`, `sync_succeeded`, `sync_failed`, `reauth_required`, `disconnected`, and `revocation_failed`. Store provider, identity ID, timestamp, outcome, and a non-sensitive reason code. Do not store provider payloads or tokens.

## Provider scopes versus QuestLog capabilities

Provider OAuth scopes stay exact and provider-specific. QuestLog capabilities describe what the application uses them for.

| QuestLog capability | Examples |
|---|---|
| `identity.profile.read` | Provider ID, name, avatar |
| `identity.authenticate` | Start a QuestLog session; currently Discord only among external providers shown in UI |
| `games.library.read` | Steam public library with user opt-in |
| `games.progress.read` | Steam achievements/playtime with user opt-in |
| `communities.membership.read` | Discord guild matching |
| `creator.channel.read` | Twitch, YouTube, Kick channel metadata |
| `creator.live.read` | Public live presence |
| `creator.analytics.read` | Public follower/subscriber/video counts |

The provider registry should declare both lists. The UI presents plain-language capabilities; the database records exact granted provider scopes.

## Incremental rollout

### Phase 0  -  inventory and one UI registry

Completed in this pass.

- Keep all existing provider columns and routes authoritative.
- Render Connected Accounts from one read-only provider registry.
- Separate authenticated identities, creator channels, and saved community links.
- Correct obvious local credential cleanup on disconnect.
- Add contract tests that ensure token fields never enter card/template data.

Rollback: remove the registry from profile context and restore the former template block. No data migration is involved.

### Phase 1  -  create empty normalized tables

- Add `ExternalIdentity`, `ExternalCredential`, and `ExternalIdentityEvent` tables.
- Do not change application reads or writes.
- Add uniqueness constraints and encrypted credential columns.
- Add an admin-only integrity report, not an edit screen.

Rollback: drop only the empty new tables.

### Phase 2  -  metadata-only backfill

- Backfill provider IDs, names, URLs, kind, and sync timestamps from legacy fields.
- Do not copy credentials yet.
- Make the backfill idempotent and produce counts for created, skipped, conflicting, and malformed rows.
- Quarantine conflicts for review; never guess which QuestLog owns a provider subject.

Rollback: truncate normalized rows. Legacy fields remain authoritative.

### Phase 3  -  dual-write provider by provider

Recommended order: Steam, Kick, YouTube, Twitch, Fluxer, Discord.

- After a successful legacy connect, write/update the normalized identity in the same application flow.
- After disconnect, mark normalized identity disconnected and keep legacy cleanup.
- Compare legacy and normalized states after every operation.
- Keep all reads on legacy fields.

Discord is last because it can authenticate, merge accounts, synchronize memberships, and migrate existing progress.

Matrix / QuestChat is excluded from dual-write and normalized migration while
the experiment is archived. Do not delete its legacy records or silently fold
them into another provider. A future decision to restore Matrix requires a new
provider review before it rejoins this rollout.

Rollback: disable the provider's normalized write flag. Existing legacy behavior continues.

### Phase 4  -  credential migration

- Migrate encrypted credentials one provider at a time.
- Record exact granted scopes on the next authorization/refresh; do not infer them permanently from source code.
- Dual-write credential rotation until read cutover is proven.
- Implement provider-side revoke where supported, with local disconnect always succeeding even if the provider is unavailable.

Rollback: legacy encrypted credential fields remain populated and authoritative until the provider has passed the retirement window.

### Phase 5  -  shadow reads and integrity monitoring

- Build card state from both sources and compare results server-side.
- Monitor missing identities, subject conflicts, stale status, invalid credentials, and sync-time differences.
- Never show comparison internals to users.
- Require an observation window with no unexplained mismatches before a provider flips.

### Phase 6  -  flip reads one provider at a time

- Enable normalized reads behind a per-provider feature flag.
- Keep legacy writes and fallback reads temporarily.
- Validate connect, sign-in where applicable, refresh, sync, disconnect, account export, and account deletion.
- Roll back by turning off only that provider's read flag.

### Phase 7  -  retire legacy columns

- Stop legacy writes only after every read consumer has moved.
- Keep a time-bounded rollback export and documented restoration procedure.
- Remove old fields in a later schema release, never in the read-cutover release.

## Required provider contract tests

Every provider must prove:

1. state/nonce and callback expiration checks reject invalid callbacks;
2. the same provider subject cannot attach to two QuestLogs;
3. connect writes identity metadata without exposing credentials;
4. refresh rotates credentials without losing the previous valid state on failure;
5. disconnect removes local credentials and updates connection status;
6. remote revoke is attempted where supported but cannot trap a user in a connected state;
7. account deletion removes identity, credentials, and events according to the privacy policy;
8. exported account data describes connections without exporting access or refresh tokens;
9. provider downtime does not break profile rendering or canonical QuestLog sign-in;
10. legacy and normalized state agree during dual-write/shadow-read phases.

## Non-negotiable rollout invariants

- QuestLog user ID remains canonical.
- No provider migration changes XP, build, tracker, library, community, or creator calculations.
- No provider becomes a sign-in method merely because it is connected.
- Fluxer stays off the public login and registration choices unless a later product decision explicitly reverses that.
- A failed provider API call cannot prevent local disconnect or account deletion.
- Secrets never enter templates, analytics, logs, exports, or the non-secret identity table.
