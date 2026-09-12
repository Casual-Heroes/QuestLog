# QuestLog security baseline remediation  -  2026-08-24

This document records the disposition of the August 24 source and public-site
baseline. It complements `outbound_request_security.md`.

## Completed in the repository and local environment

- Upgraded Django from 5.2.16 to 5.2.17.
- Upgraded DOMPurify from 3.0.6 to 3.4.14 and pinned the downloaded artifact
  with SHA-384 Subresource Integrity.
- Ran `pip-audit` across the complete Python lock, found four additional
  vulnerable packages, and upgraded aiohttp, cryptography, h2/hpack, and
  sqlparse to their reported fixed versions. The follow-up audit reports no
  known vulnerabilities.
- Bound Steam OpenID linking to a cryptographically random, single-use browser
  session state with a ten-minute lifetime.
- Require Steam's provider endpoint, claimed identity format, signed security
  fields, and exact initiated `openid.return_to` before linking an identity.
- Removed Steam and Google API credentials from URLs, enforced HTTPS for
  credentialed remote requests, disabled sensitive redirects, and installed
  final-boundary credential log redaction.
- Limited CSP reports to 16 KiB, require the expected JSON shape, truncate and
  flatten attacker-controlled fields, and redact URL secrets before logging.
- Added `object-src 'none'`; the existing `base-uri 'self'` and constrained
  `form-action` allowlist remain in force.
- Changed the production `app` logger from DEBUG to INFO.
- Made the CSRF cookie host-only.

## Deliberately not changed without a compatibility or infrastructure pass

- `unsafe-eval` remains temporarily because the standard Alpine build and
  existing inline Alpine expressions depend on it. Removing it immediately
  breaks interactive pages. Migrate and test the templates against
  `@alpinejs/csp`, then remove the directive.
- The application session cookie remains domain-wide. Making it host-only can
  break intentional cross-subdomain sign-in and will log users out. Decide the
  Casual Heroes/QuestLog SSO boundary before changing it.
- Cloudflare forwarding headers remain trusted. The firewall/origin must be
  checked to ensure only Cloudflare and explicitly approved internal sources
  can reach the origin before changing address parsing.
- Edge and application security headers remain duplicated until the nginx and
  Cloudflare configurations are inventoried and one layer is chosen as owner.
- The stale root `views.py` was not deleted because removal is destructive and
  its deployment/import history should be confirmed first. Production routes
  currently import `app.views`.

## Deployment work still required

1. Deploy the changed lock and rebuild/restart every Python service using this
   virtual environment.
2. Rotate the historically logged Steam and Google keys.
3. Load the privacy-safe nginx and Gunicorn access-log formats documented in
   `outbound_request_security.md`.
4. Preserve historical logs for the Steam incident, then redact or expire them
   under an explicit retention decision.
5. Verify the production CSP, cookie scope, headers, and Steam-link flow after
   restart.

## Verification

- Targeted security/authentication regression tests: passing.
- `python manage.py check`: passes with the existing unrelated
  `admin_tools.W001` warning.
- `pip check`: no broken requirements.
- `pip-audit -r requirements.txt`: no known vulnerabilities after upgrades.
- `git diff --check`: clean.
