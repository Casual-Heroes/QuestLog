# SoulsLike Database production security and flow audit

Date: 2026-09-03

Status: **Conditional pass for a controlled production promotion.** The Game
Database and connected builder flow passed the focused regression suite. The
remaining gates are operational checks during the production deployment, not
unresolved database calculation defects.

## Scope

- Elden Ring 1.17 database, affinity calculations, builder comparison, boss
  matchup, and Journey collection handoff.
- Elden Ring Reforged 2.3.3.2 equivalents, including Fortunes, Curios,
  Runeforging, Enkindling, and Reforged-only affinity paths.
- No Rest for the Wicked database routing and its purpose-built catalog pages.
- Mortal Shell II database and builder integration.
- Remnant 2 return-status surface. Its calculator and item database remain
  intentionally unavailable until the authoritative game-data and image scan
  arrives.
- Shared authentication, CSRF, CSP, response headers, dependencies, scraping
  controls, database access patterns, and public/private build boundaries.

## Product flow result

The former Simple/Full toggle is now a real **Quick view / Detailed stats**
choice.

- Quick view keeps the columns needed to scan and compare a category.
- Detailed stats adds decision-changing mechanics: complete damage channels,
  scaling, upgrade paths, requirements, defenses, status behavior, special
  effects, source confidence, and game-specific mechanics.
- Search, filter, sort, page size, page number, and detailed-view state survive
  navigation through URL state. The detail preference also persists locally.
- The game selector changes databases immediately and resets game-specific
  category/build state, preventing ER and ERR data from being mixed.
- Mobile cards and desktop tables are rendered from the same normalized rows.
- Raw regulation IDs are not presented as player explanations.

No Rest for the Wicked keeps its purpose-built, server-paginated category
layouts. Those pages already expose their category-specific details and do not
show a misleading Quick/Detailed control.

## OWASP-aligned findings

### A01 Broken access control

- Public catalog reads contain game data only.
- Private build comparison still requires either a public build or the current
  owner. A share token alone does not grant private access.
- Adding a weapon to Items to Collect requires a verified member, POST, CSRF,
  an owned build, and an active Journey linked to that build.
- Game names, categories, build tokens, and dynamic table choices are selected
  from closed server-side allowlists.

Result: pass.

### A02 Cryptographic failures

- Production uses HTTPS redirect, one-year HSTS with subdomains and preload,
  Secure/HttpOnly/Lax session cookies, and a Secure/Lax host-only CSRF cookie.
- No secrets are embedded in database templates or JSON responses.

Result: pass. The cross-subdomain session cookie is an intentional existing
architecture decision; every trusted subdomain must remain under the same
operational security boundary.

### A03 Injection

- SQL values are bound parameters. Dynamic table identifiers are chosen only
  from fixed mappings.
- Search and identifier inputs are length-bounded; numeric attributes and
  result limits are clamped.
- JavaScript-generated catalog content is HTML-escaped and URL components are
  encoded before insertion.
- The CSP source sweep found and removed remaining dynamic inline-style writes
  in the new Mortal Shell II pages.

Result: pass.

### A04 Insecure design

- ER and ERR use separate regulation bundles, endpoints, colors, boss
  registries, and calculation contexts.
- A calculation cannot silently cross from one game to another.
- Unknown acquisition, localization, or conditional effects remain explicit
  instead of being guessed or borrowed from a wiki.
- Remnant 2 remains read-only and data-gated.

Result: pass.

### A05 Security misconfiguration

- Production CSP no longer includes `unsafe-inline` for scripts or styles.
- `script-src-attr` and `style-src-attr` are both `none`; nonce authorization is
  required for the existing script and style blocks.
- `object-src` is `none`, `frame-ancestors` is `none` in production,
  `base-uri` is `self`, and form destinations are allowlisted.
- Permissions Policy, nosniff, strict-origin referrer policy, clickjacking
  protection, and HSTS are present.

Residual item: standard Alpine still requires `unsafe-eval`. Migrate to the
Alpine CSP build or remove Alpine before claiming a CSP with no script
evaluation exception.

Operational cleanup: nginx and Django currently emit duplicate security
headers on production, including conflicting X-Frame-Options values. Browsers
apply the stricter framing protection, but the duplicate nginx values should
be removed during a separate infrastructure change after confirming embedded
surfaces.

Result: pass with documented hardening follow-up.

### A06 Vulnerable and outdated components

The current advisory scan first found the unused production dependency chain
`safety -> nltk`, including 2026 NLTK advisories. Safety is an operator audit
tool, not application runtime code, so `safety`, `safety-schemas`, and `nltk`
were removed from the production requirements file. The scanner can remain in
an operator environment.

The second audit of `requirements.txt` reports no known vulnerabilities.
`pip check` reports no broken installed requirements.

Result: pass.

### A07 Identification and authentication failures

- Existing verified-account gates, server-side sessions, CSRF middleware, and
  per-user mutation limits remain in force.
- The database adds no anonymous write path.

Result: pass.

### A08 Software and data integrity failures

- ER, ERR, NRFTW, and MS2 data releases retain version and digest metadata.
- Immutable downloadable datasets use content-addressed URLs and long-lived
  immutable caching; stale revisions are rejected.
- Player-facing calculations use the active versioned game bundle rather than
  a different game's fallback.

Result: pass.

### A09 Security logging and monitoring failures

- Rejected CSRF requests, scraper blocks, rate limits, and security events are
  logged without returning private details to the client.
- Application logging uses the redacting formatter and production app logging
  is INFO rather than DEBUG.
- CSP reports are bounded, sanitized, rate-limited, and accepted without
  exposing report contents to callers.

Result: pass.

### A10 Server-side request forgery

The database pages perform no server-side URL fetches from user input. Catalog
data is local or loaded from QuestLog's own immutable endpoints.

Result: pass.

## Abuse and performance review

- Boss matchup and weapon ranking endpoints are IP-rate-limited.
- The Journey mutation is user-rate-limited.
- Immutable bulk downloads are rate-limited and cacheable.
- Raw API responses receive `X-Robots-Tag: noindex, nofollow, nosnippet`.
- General catalog endpoints are intentionally public for the site and desktop
  sync. Before promotion, confirm Cloudflare edge rate limits and caching for
  `/api/soulslike/` rather than applying a small origin limit that could break
  legitimate multi-category browsing.
- Shared ER/ERR lists currently fetch at most 1,000 records and paginate in the
  browser. Current catalogs fit that boundary. Move to server pagination before
  any category can exceed 1,000 records.

## Accessibility and usability review

- The detail switch exposes `aria-pressed` state and a plain-language
  description.
- Database tables have captions; pagination is a labelled navigation region.
- Game selection warns screen readers that selection navigates immediately.
- Controls have labels and keyboard-operable native inputs.
- The shared system font, reduced weight, no text shadow, and muted copy scale
  remain active on the database and builder surfaces.

Remaining manual gate: keyboard-only and mobile visual smoke checks in a real
browser after production static collection.

## Test evidence

- 68 focused Game Database, access-control, CSRF, CSP-configuration, write
  security, and scraping tests: pass.
- 207 cross-game hub, ER/ERR weapon, affinity, NRFTW, Mortal Shell II, and
  collection integration tests: pass.
- 10 executable CSP and CSP-report tests: pass.
- 50 shared authentication, security-baseline, and primary-navigation tests:
  pass.
- JavaScript syntax checks for the shared database and Mortal Shell II builder:
  pass.
- `manage.py check --deploy`: pass with no issues. The required admin-tools
  loader is now configured explicitly alongside the normal filesystem and app
  template loaders.
- TEST smoke checks for ER weapons, ERR Fortunes, NRFTW weapons, MS2 weapons,
  Discover, and LFG calendar: HTTP 200.

The full CSP test module still contains a non-security typography assertion
that rejects em dashes in player-facing prose. That assertion is separate from
the passing executable-content checks and should be moved to a product-copy
lint suite rather than used as a security gate.

## Production promotion gates

1. Promote an explicit reviewed file allowlist; do not copy the dirty TEST
   worktree wholesale.
2. Install the revised requirements and rerun the production dependency audit.
3. Run the idempotent schema-enforcement commands required by the promoted
   features. TEST needed `ensure_community_event_delivery`; verify production
   schema before the service reload.
4. Collect static files and reload the existing hardened Gunicorn service.
5. Verify the enforced production CSP contains nonces and does not contain
   `unsafe-inline`.
6. Smoke-check database game switching, Quick/Detailed state, affinity
   recalculation, boss matchup, a private build, an owned Journey write, and
   public Discover/LFG pages.
7. Confirm Cloudflare rate limits for public catalog APIs.
8. Keep Remnant 2 calculator/database writes disabled until its authoritative
   scan is imported and validated.

With those deployment checks completed, this release is suitable for a
controlled production rollout with rollback files prepared.
