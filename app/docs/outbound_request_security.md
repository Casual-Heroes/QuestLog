# QuestLog outbound request security

Reviewed: 2026-08-24

The broader framework, OpenID, CSP, and dependency remediation from the same
review is recorded in `security_baseline_2026-08-24.md`.

## Policy

- Credentials sent to external services require HTTPS with normal certificate
  verification. Plain HTTP is allowed only for an explicitly approved loopback
  service because traffic never leaves the host.
- API keys use a provider-supported request header instead of a query parameter.
  If a provider only accepts a query credential, it must remain on HTTPS, must
  never be logged, and requires an explicit code-review exception.
- Credentialed requests do not follow redirects unless a flow has a specific,
  reviewed reason to do so.
- Every outbound request has a finite timeout.
- Application logs are formatted through the global credential redactor. Query
  secrets, authorization values, OAuth secrets, and webhook path tokens are
  removed from messages and tracebacks.
- Desktop API authentication uses `X-Listener-Key`; URL API-key authentication
  is unsupported.

## Changes made

- Steam Web API calls now use Valve's supported `x-webapi-key` header. The key
  is absent from prepared URLs and redirects are disabled.
- Google/YouTube server API calls now use `X-Goog-Api-Key` rather than `?key=`.
- IGDB/Twitch client credentials are submitted in the HTTPS POST body, not the
  token endpoint URL.
- OAuth and provider calls received missing timeouts.
- The API-key-bearing listener exchange response is `Cache-Control: no-store`
  and `Referrer-Policy: no-referrer`.
- Palworld Basic authentication is refused over LAN HTTP. Configure HTTPS on
  the Palworld REST endpoint or terminate TLS in a local reverse proxy.
- Gunicorn and nginx privacy log formats are provided under `deploy/`; they log
  the request path without the query string.

## Findings requiring credential rotation

The audit did not print credential values. It found historical key-bearing URLs
in local logs:

- Steam: 287 matches
- Google: 116,296 matches
- Discord/Fluxer webhook path tokens: 0 matches
- GIPHY: 0 matches

Treat the Steam and Google keys as exposed. Revoke them, create replacements,
update the server environment, and restart every process that consumes them.
Do not paste either replacement key into a command line, issue tracker, chat, or
shell history.

Historical logs have not been deleted or rewritten. Preserve them until the
account incident has been investigated; then redact or securely expire them
according to the retention policy.

## Deployment checklist

1. Revoke and replace `STEAM_API_KEY` and `YOUTUBE_API_KEY`.
2. Restrict the Google key to the YouTube Data API and the production server IP.
3. Restart Gunicorn and all Steam/creator polling timers after updating secrets.
4. Load `deploy/gunicorn_security.conf.py` in the Gunicorn service.
5. Include `deploy/nginx/questlog-private-access-log.conf` in nginx and select
   `questlog_privacy` for the QuestLog virtual host.
6. Change `PALWORLD_REST_URL` to an HTTPS endpoint before re-enabling its health
   card. Plain LAN HTTP will now fail closed.
7. Run the security regression tests before deployment:

   ```bash
   chwebsiteprj/bin/python manage.py test \
     app.test_outbound_request_security \
     app.test_steamquest_search \
     app.test_realm_status
   ```

8. Re-run a filenames/counts-only log audit. Never print matching lines:

   ```bash
   find logs -type f -print0 | xargs -0 grep -IlE \
     'api\.steampowered\.com[^[:space:]]*[?&]key=|googleapis\.com[^[:space:]]*[?&]key='
   ```

## Account incident boundary

A standard Steam user Web API key is not a Steam login credential and does not
by itself bypass Steam Guard. Its appearance in logs is still a security event,
but it does not establish the cause of the account takeover. Treat phishing,
stolen browser/session data, malware, and compromise of the linked email as
parallel incident paths.
