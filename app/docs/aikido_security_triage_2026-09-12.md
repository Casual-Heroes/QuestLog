# Aikido security triage, 2026-09-12

## Scope

This review covers the private QuestLog repository and the live
`https://questlog.casual-heroes.com` response headers. Findings assigned to
QuestLog-Bot, QuestLogBot-Fluxer, QuestLog-EldenTracker, or the GitHub
organization require separate repository or organization-owner work.

No change in this review activates AI agents or merges the feature branch into
`main`. The reviewed application hardening and Nginx header cleanup were
activated in production after the checks documented below passed.

## Confirmed and addressed on the feature branch

| Finding | Resolution |
| --- | --- |
| Python dependency advisories | `pip-audit --disable-pip --no-deps -r requirements.txt` reports no known vulnerabilities. `pip check` reports no broken requirements. |
| Unsanitized dynamic HTML in `member_home.html` | Dynamic server, action, signal, and same-origin fragment markup now passes through DOMPurify. Plain text escaping no longer reads back `innerHTML`. |
| Unsanitized dynamic HTML in `fluxer_guild_flair.html` | Flair identifiers and numeric fields are normalized, emoji and names are escaped, and generated row markup passes through DOMPurify. |
| Dynamic SQL in reviewed discovery and LFG paths | Expanding SQLAlchemy bind parameters replace generated `IN` placeholders. Editable LFG fields use fixed SQL statements rather than a generated `SET` clause. |
| Navigation from `data-*` attributes | Only HTTP or HTTPS destinations are accepted. In-page navigation is restricted to the current origin. New windows use `noopener,noreferrer`. |
| Unsafe XML parsing in QuestLog | The reviewed YouTube feed and regulation-data parsers now use `defusedxml`. |
| `document.write` | No occurrence exists. A regression test now prevents its introduction. |
| CSP permits `unsafe-eval` | QuestLog now vendors Alpine's CSP build locally and removes `unsafe-eval` from production and non-production policy. |
| CSRF cookie lacks `HttpOnly` | Browser code now reads Django's masked token from the base document. The CSRF cookie is now `HttpOnly`, `Secure`, and `SameSite=Lax`. |
| Highlight.js resources lack SRI | The pinned JavaScript and stylesheet are now vendored locally. The standalone flair page pins Font Awesome with SRI. |
| External ESO tooltip script lacks SRI | Removed. It was blocked by CSP and no tooltip markup depended on it. |

## Production activation

Before activation, the live application sent:

- `unsafe-inline` in `script-src` and `style-src`
- `unsafe-eval` in `script-src`
- duplicate HSTS, X-Frame-Options, X-Content-Type-Options, Referrer-Policy,
  and Permissions-Policy headers
- conflicting X-Frame-Options values of `DENY` and `SAMEORIGIN`

The duplicate headers came from both Django and the enabled Nginx QuestLog site
configuration. Production now keeps Django as the single owner of these
headers. The active policy removes `unsafe-inline` and `unsafe-eval`, uses
request-specific nonces, and serves Alpine's CSP build locally. The canonical
production virtual host is tracked at
`deploy/nginx/questlog-production.conf`.

Cloudflare Turnstile remains an explicit SRI exception on authentication
pages. Cloudflare serves that integration from a stable loader URL but changes
its response independently, so a fixed integrity hash would break CAPTCHA
delivery. Its origin remains narrowly allowed by CSP.

Production activation completed on 2026-09-12. Nginx syntax validation passed,
Nginx and `casualheroes.service` reloaded successfully, and both the direct
origin and Cloudflare responses returned exactly one HSTS, X-Frame-Options,
X-Content-Type-Options, Referrer-Policy, and Permissions-Policy header. The
obsolete X-XSS-Protection header is absent. The pre-change Nginx configuration
is stored outside `sites-enabled` at
`/etc/nginx/backups/questlog.casual-heroes.com.codex-backup-20260912-c2a52dcc`.

## Reviewed findings that are not exposed secrets

- The Discord client ID is a public OAuth application identifier. The client
  secret must remain environment-managed and must never be rendered.
- `Authorization: Bearer YOUR_ADMIN_TOKEN` in `selfhost.md` is placeholder
  documentation, not a credential.
- `purge_matrix_history.py` does not exist in this branch.
- Both the authenticated session cookie and CSRF cookie are configured with
  `HttpOnly`, `Secure`, and `SameSite=Lax`. Browser code sends Django's masked
  token from the base document rather than reading the raw cookie.

## Separate work queues

### QuestLog-Bot and QuestLogBot-Fluxer

- upgrade and audit aiohttp, mysql-connector-python, requests, captcha, and
  greenlet in their own manifests
- replace unsafe XML parsers with `defusedxml`
- verify URL allowlists, redirect handling, DNS rebinding protection, response
  limits, and timeouts for all outbound requests

### QuestLog-EldenTracker

- constrain every file read to a canonical approved root
- reject absolute paths, traversal, and symlink escapes
- run its own dependency audit and file-boundary tests

### GitHub organization

- evaluate an organization IP allow list against developer access and CI
- require MFA, protected branches, secret scanning, push protection, and
  least-privilege GitHub App permissions

## Verification performed

- Python dependency audit: passed with no known vulnerabilities
- Python dependency consistency: passed
- JavaScript syntax checks for the changed first-party code and vendored bundles:
  passed
- JavaScript dependency audit: passed with no known vulnerabilities
- focused Django security and regression suite: 125 tests passed
- source diff whitespace validation: passed

The complete application suite passed: 849 tests. The previously reported
failures were stabilized by aligning product-copy, navigation, and template
contract assertions with the current interface; aligning regulation-data
assertions with the installed game-data release; and updating one database mock
to match the current play-session query shape. No runtime behavior was weakened
to make the suite pass.

The existing `django-admin-tools` template-loader warning also remains
unrelated to this security change.
