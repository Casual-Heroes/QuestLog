# SoulsLike Journey UI production security review

Date: 2026-09-02

Scope: Journey-first SoulsLike Hub, Build Workshop, My Journeys, Community Builds, Community Journeys, and the read-only Remnant 2 return-status surface.

This is a narrow production promotion. It does not authorize unrelated TEST changes, new schemas, game-data imports, dependency changes, or reactivation of retired Remnant 2 write APIs.

## Deployment controls

- Promote an explicit file allowlist only; never copy the dirty TEST worktree wholesale.
- Create a timestamped backup of every overwritten production file before mutation.
- Do not run database migrations for this release. Optional game tables are detected before use.
- Compile Python, run Django checks and targeted regression tests before reload.
- Reload Gunicorn with its existing systemd sandbox and verify that the old workers are replaced.
- Perform read-only public and authenticated smoke checks. Roll back the allowlist from backup if a required route, API, security header, or privacy boundary fails.

## OWASP-aligned review

### A01 Broken access control

- My Builds and My Journeys remain login-required and query by the current user ID.
- Public discovery queries require `is_public=1` and exclude banned users.
- Archived/deleted journey state is excluded from community discovery.
- Remnant 2 write routes remain disabled; only a read-only return-status route is enabled.

### A02 Cryptographic failures

- This release introduces no credentials, tokens, cryptographic storage, or environment changes.
- Existing HTTPS, secure production cookies, and server-side sessions remain unchanged.

### A03 Injection

- Request game values are allowlisted before query construction.
- All user-controlled query values use SQLAlchemy bound parameters.
- Dynamic table names and SQL fragments are selected only from fixed server-side constants.
- Search input is capped at 100 characters and applied to a bounded result set.

### A04 Insecure design

- Build discovery and journey discovery have separate data contracts. A public build is not treated as play evidence.
- Evidence states derive from public journey records and boss-clear records, not user-authored labels.
- Missing optional tables produce explicit empty/returning states without cross-game fallback.

### A05 Security misconfiguration

- Production remains behind the existing nginx/Cloudflare boundary and hardened `casualheroes.service` systemd unit.
- Content Security Policy nonces remain on inline script/style blocks.
- No inline event handlers or new unsafe CSP directives are introduced by this release.

### A06 Vulnerable and outdated components

- This release changes no dependencies. The existing dependency baseline remains Django 5.2.17 with the previously audited lock.

### A07 Identification and authentication failures

- Existing authentication, verification, CSRF, rate limiting, and session middleware remain unchanged.
- Community voting still requires a verified member; public reads do not silently gain write authority.

### A08 Software and data integrity failures

- Only reviewed TEST files in the deployment allowlist are promoted.
- No wiki or third-party gameplay values are imported in this release.
- Future game data must retain version, provenance, hash, and confidence metadata.

### A09 Security logging and monitoring failures

- Existing application and security middleware logging remains active.
- Production smoke checks verify status codes without logging credentials or private response bodies.

### A10 Server-side request forgery

- This release adds no server-side fetches.
- Stored livestream links are restricted to HTTPS and an explicit Twitch, YouTube, or Kick hostname allowlist.
- Twitch usernames are restricted to the platform's safe username character set before URL construction.

## Client-side output handling

- Django autoescaping remains enabled for journey cards.
- JavaScript-rendered build text is HTML escaped before insertion.
- Avatar URLs are restricted to known media prefixes and escaped before insertion.
- Detail URLs are server-generated; numeric metrics are explicitly converted to numbers.

## Known repository-wide test debt outside this release

The global CSP source sweep currently reports pre-existing inline-style/event issues in Mortal Shell II and an admin template, plus typography-policy failures in unrelated templates. None of those files are introduced or promoted by this allowlist. They remain separate remediation work and must not be represented as passing.

The existing `admin_tools.W001` Django system-check warning also remains. It predates and is independent of this release.

## Remnant 2 decision

The legacy schema is useful only for preserving public build/journey visibility and understanding the former domain model. It is not sufficient for the rebuilt calculator or database because provenance, patch identity, current item relationships, upgrade curves, and a complete original image mapping have not been verified.

Production may expose the return-status hub and read legacy public records when those tables exist. New builder, calculator, database, collection, and write functionality must wait for the full game-data scan and image export.

## Game Database phase (TEST only)

The LoadoutDB-inspired Game Database work remains in TEST until its separate
production allowlist and acceptance run are approved.

- Catalog and calculation routes are read-only. The one explicit mutation adds
  a verified weapon to Items to Collect for an owned, active linked Journey; it
  cannot edit build equipment, mark an item collected, or target ended/foreign
  Journeys.
- `game` and category inputs are allowlisted, build tokens are length- and
  character-restricted, weapon names must resolve against the immutable current
  regulation bundle, and calculator attributes are clamped to `1..99`.
- Existing catalog queries use bound SQL parameters. Dynamic table names are not
  accepted from these routes.
- The bulk weapon-ranking endpoint is IP rate-limited, response-cached as
  private, and returns only public regulation calculations - not user state.
- Private build comparison continues through the existing build-detail access
  check (`is_public=1` or current session owner). A token alone does not bypass
  that check.
- New inline styles and scripts carry the request CSP nonce. Dynamic catalog
  strings are escaped before HTML insertion, and item-detail paths use URL
  encoding.
- The server declares the calculation boundary: status buildup, motion values,
  temporary effects, conditional effects, and unverified acquisition are not
  silently treated as exact values.
