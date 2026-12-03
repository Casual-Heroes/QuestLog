# Desktop Your Day v1

The native panel reads today's saved workout and current weather for the
owner's saved city. QuestLog determines the date from the saved IANA time
zone, using UTC when a zone is unavailable. The owner edits preferences on
the website. Desktop sends no time, coordinates, account ID or request body.

| Method | Path |
| --- | --- |
| GET | `/api/v1/alfador-ai/desktop/your-day/manifest/` |
| GET | `/api/v1/alfador-ai/desktop/your-day/` |

Both use HTTPS, `Authorization: Bearer <current Alfador AI access token>`,
and `X-Alfador-Device: <installation ID bound to the access token>`. Send
no cookies, Origin header, or query parameters. The manifest is private and
returns the relative snapshot path only after permission is verified.
Keep the authentication header on the configured QuestLog origin.

The permission starts off. The configured QuestLog dashboard owner can
allow or revoke Your Day for an individual AI connection from
`/alfador-ai/connections/`. The browser action requires the owner session
and CSRF protection. Authorization persists across access-token refresh on
that connection. A replacement connection requires a fresh Your Day
approval. Revoking either permission or the underlying connection stops
subsequent reads. The server rechecks authorization after the weather
request before replying. Discard rendered data when access is lost.

See [synthetic responses](desktop-your-day-v1.fixtures.json). A successful
snapshot has `schema`, `time_zone`, `local_date`, `weather`, and `workout`.
Weather is `ready`, `no_saved_city`, or `unavailable`. Ready weather has
`city`, `units` (`celsius` or `fahrenheit`), integer `temperature`, and ISO
8601 `observed_at`. Unavailable weather includes the saved city. The
workout is `ready` with `title` and `plan`, or `no_plan`. Treat text as
plain text. A blank saved plan is valid. Provider failures do not hide
today's workout. The client should use the observation time when displaying
weather and should not persist private responses.

The standard error envelope contains `error` and `request_id`. Handle
400 invalid request, 401 invalid or expired AI access, 403 Your Day
permission denied, 409 settings changed during the read, 429 rate limited,
and 503 service unavailable. Respect `Retry-After`. Stop reads on 401 or
403 until the corresponding validated connection or approval is available.
An absent route means the server has not enabled this contract. Calendar,
trips, watchlists and other Personal data are outside this contract.

## Server A staging and recovery

The migration adds one empty table keyed to the existing AI grant. It
imports no approvals. Run the schema command against a disposable database
during staging. After separate release approval, apply and verify the
schema on Server A before loading the exact reviewed source.

```bash
chwebsiteprj/bin/python -B manage.py prepare_alfador_desktop_your_day --apply
chwebsiteprj/bin/python -B manage.py prepare_alfador_desktop_your_day
```

Verify the authenticated discovery and snapshot with a synthetic paired
device and deny the same read after revocation. Repeat the guest and
signed-in checks at nginx and through the public path. Before staging
a release candidate, run the repository Tracker continuity check and
the Your Day regression suite.

To roll back an activated release, restore the previously verified source
and reload through the approved release procedure. The prior routes
ignore the new table. Keep the table and audit entries for recovery, and
verify the native routes are no longer served. Browser preferences and
existing AI and Tracker connections remain available.
