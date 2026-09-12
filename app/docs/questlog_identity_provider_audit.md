# QuestLog identity and provider audit

Status: first-pass implementation audit, August 2026.

## Identity rule

QuestLog identifies the gamer. External services authenticate or enrich that gamer.

Today, a signed-in account is represented by Django authentication plus a `WebUser` product profile. Provider identifiers are stored directly on `WebUser`; creator-channel credentials are stored on `WebCreatorProfile`. That works, but it mixes the canonical QuestLog identity with optional external identities. The immediate UI now calls this out without changing authentication.

## Provider inventory

| Provider | Product role | Current authorization | Requested provider access | Current storage | Can sign in to QuestLog? |
|---|---|---|---|---|---|
| Email/password | Canonical web authentication | Django session, verified email | QuestLog credentials only | Django user plus encrypted email on `WebUser` | Yes |
| Discord | Community identity | OAuth 2 | SSO: `identify email`; account link: `identify guilds` | ID/name on `WebUser`; encrypted access/refresh tokens and expiry after the account-link flow | Yes |
| Fluxer | Community identity | OAuth 2 | SSO: `identify email`; account link: `identify` | ID/name on `WebUser`; encrypted access/refresh tokens and expiry after linking | Legacy route remains, but it is intentionally not offered on login/registration |
| Steam | Gaming account | OpenID plus Steam Web API | Public Steam identity; library/progress reads depend on Steam privacy and QuestLog opt-ins | ID, name, avatar, profile URL and synced/opt-in fields on `WebUser` | No |
| QuestChat / Matrix | Archived experiment | Public integration disabled August 2026 | None while archived | Legacy Matrix ID, username, spaces, and bridge records are retained only for rollback/recovery | No |
| Twitch | Creator channel | OAuth 2 | `user:read:email channel:read:subscriptions` | ID/name, channel URL/counts, encrypted access/refresh tokens, expiry and sync time on `WebCreatorProfile` | No |
| YouTube | Creator channel | Google OAuth 2 | `youtube.readonly` | Channel ID/name/URL/counts, encrypted access/refresh tokens, expiry and sync time on `WebCreatorProfile`; channel ID is also denormalized on `WebUser` | No |
| Kick | Creator channel | OAuth 2 | `user:read channel:read` | ID/name/slug/URL/counts, encrypted access/refresh tokens, expiry and sync time on `WebCreatorProfile` | No |
| Stoat | Profile/community link | None | None | User-supplied invite URL | No |
| Root | Profile/community link | None | None | User-supplied invite URL | No |

Discord and Fluxer also have dashboard-only OAuth sessions. Those sessions authorize access to platform dashboards and are not canonical QuestLog identities. They should remain visually and conceptually separate from Connected Accounts.

## Flow audit

### Email and canonical session

- Email/password and Discord SSO create the Django session used by the website.
- `WebUser` is the QuestLog-facing identity and profile.
- Email is duplicated between Django and `WebUser`; `WebUser.email_enc` is encrypted.
- The two-record relationship should be documented and eventually enforced explicitly, but it should not be rewritten during provider migration.

### Discord

- SSO can create an account, log in an existing Discord-linked user, or match exactly one existing account by a provider-verified email.
- SSO uses an access token only to retrieve identity/email and does not persist that token.
- The explicit link flow stores encrypted access and refresh credentials, reads the user's guilds, matches QuestLog communities, and performs existing XP/community migration behavior.
- Disconnect removes the provider identity, stored credentials, expiry, and non-privileged matched community memberships. Credential cleanup was corrected in this pass.
- The old email merge queried the encrypted `WebUser.email` property as a database column. This pass moves the lookup to the canonical Django email record, requires an explicit provider verification flag, and refuses ambiguous matches.
- No Discord token-refresh path was found for the stored account-link credential. Calls that need the guild list may stop working when it expires. This belongs in the provider-specific migration work.

### Fluxer

- The SSO code still exists, but Fluxer is intentionally absent from registration and login UI.
- The explicit link flow stores encrypted credentials, matches communities, and performs the existing one-time XP migration.
- The Steam-now-playing command can refresh Fluxer credentials when custom-status sync is used.
- Disconnect clears identity, credentials, expiration, custom-status opt-in, and non-privileged matched community memberships.

### Steam

- Steam OpenID verifies ownership of a Steam identity; QuestLog does not store a Steam password or OAuth token.
- A duplicate-link check prevents the same Steam ID being attached to two QuestLogs.
- Achievement, playtime, launch, current-game, and library sharing are separate user opt-ins.
- Disconnect removes the Steam identity/profile fields. Historical QuestLog activity and XP derived before disconnect are retained. That retention rule must be stated in privacy copy before normalization.

### QuestChat / Matrix

- The experiment is archived and is no longer shown in Connected Accounts,
  profile/community forms, public directories, navigation, or the unified bot
  dashboard.
- Public Matrix linking, Matrix dashboards, and Matrix bridge routes return 404 while
  `PUBLIC_MATRIX_ENABLED` remains disabled. Admin archive reads remain
  available for recovery.
- The separate Casual Heroes QuestChat landing currently points people to
  Fluxer and is not a Matrix identity surface; archiving Matrix does not turn
  that Fluxer link into a 404.
- Existing Matrix identity, space, bridge, and community records were not
  deleted. New Matrix communities and links are rejected by active APIs.

### Twitch

- The link stores encrypted access/refresh credentials and public channel metadata.
- The scheduled live-status job refreshes public follower/live data without using the user's refresh token.
- A refresh helper exists, but no QuestLog-specific recurring credential refresh was found.
- Disconnect performs best-effort provider revocation and clears all local channel metadata and credentials.

### YouTube

- The link requests only the read-only YouTube scope and stores encrypted offline credentials.
- The scheduled job updates public channel/video/live information using configured API access.
- The local disconnect clears all credentials and metadata, including the denormalized `WebUser` channel fields.
- The disconnect does not currently call Google's revocation endpoint. Add provider revocation during its isolated migration step; do not block local disconnect if the provider is unavailable.

### Kick

- The link stores encrypted credentials and channel metadata.
- No recurring token-refresh or provider-side revoke path was found.
- Disconnect clears local credentials and metadata.

## Current risks and gaps

1. Provider data is spread across `WebUser` and `WebCreatorProfile`, so common policies cannot be enforced in one place.
2. OAuth scopes are not stored with each grant. The code tells us what was requested, but not what an individual user actually granted.
3. `connected_at`, `last_verified_at`, connection status, revocation state, and provider errors are not normalized.
4. Creator providers have richer metadata and credentials than gaming/community providers, yet the old UI presented them as equivalent rows.
5. Some old Twitch/YouTube fields on `WebUser` can look connected even when no valid creator OAuth connection exists.
6. Provider refresh and revocation behavior is inconsistent.
7. The scheduled creator sync writes Twitch's sync timestamp even in a YouTube-only update. Fix this when the sync worker is moved to normalized identities.
8. Provider callbacks use state and expiration checks, but their duplicate-link checks and merge policies should be covered by provider-contract tests before read paths move.

## UI decision implemented in this pass

Connected Accounts is now registry-driven and grouped into Gaming account, Community identity, and Creator channel. Every card shows:

- connected state and account label;
- what the connection enables;
- what QuestLog stores;
- a direct connect or disconnect action;
- existing Steam privacy controls where relevant.

Stoat and Root are shown as Community links because they are saved URLs, not authenticated identities. Social profile URLs remain profile links, not Connected Accounts.

Matrix / QuestChat is deliberately absent from the active registry. This is a
product retirement, not a data migration; restoring it requires an explicit
feature-flag decision and a review of the archived UI before public routes are
re-enabled.
