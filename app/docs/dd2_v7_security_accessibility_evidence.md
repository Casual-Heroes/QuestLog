# Dragon's Dogma 2 V7 security and accessibility evidence

Status: source gate complete; production and hands-on runtime gates pending

Authority release: `dd2-25290080-site-v7-complete-wiki`, revision 4,
Steam build `25290080`.

This document records engineering evidence. It does not claim OWASP, NIST, or
WCAG certification.

## Threat model and authorization matrix

The protected assets are the pinned release identity, catalog integrity,
concealed spoiler data, private saved builds, sharing choices, Journey build
snapshots, formula integrity, and manifest-backed media.

| Boundary | Anonymous | Verified owner | Operator | Enforcement |
| --- | --- | --- | --- | --- |
| Public wiki/search/assets | Bounded active-release read | Same | Same | Public-only rows, server spoiler projection, rate limits |
| Matchup calculation | Bounded calculation | Same plus own saved build | Same | Numeric bounds, supported branches only, owner or public-build read |
| Saved build read | Public token/build only | Own private and public builds | No implicit bypass | Owner predicates and explicit public visibility |
| Saved build write/delete | Denied | Own objects only | No implicit bypass | Verified session, CSRF, owner predicate, normalized field allowlist |
| Journey snapshot | Denied | Own compatible DD2 build only | No implicit bypass | Web and desktop ownership checks before version snapshot |
| Import/schema/activation | Denied | Denied | Management command only | Pinned archive validation and explicit `--activate` publication |

Trust boundaries and attack capabilities are also captured in Codex Security
scan `5dc1aa29-e556-447f-b365-5f798f1dab5c` under the local Codex scan store.
The completed scoped scan reported zero findings. Its immutable snapshot was
taken before the final spoiler-link, global search, comparison, and evidence
edits, so the current 138-test focused run, 362-test SoulsLike regression
run, compile check, Django check, and authority dry-run are the current-tree
evidence for those final changes.

## Minimum-control matrix

| Control | Status | Evidence or remaining gate |
| --- | --- | --- |
| Input | Satisfied in source | Pinned schemas, release/build identity, duplicate path and stable-ID rejection, finite/bounded user input, normalized saved state |
| Output | Satisfied in source | Django escaping, no raw game HTML, no unsafe HTML insertion, concealed entities, relations, schedules and stock projected before serialization |
| Authorization | Satisfied in source | Owner-scoped build mutations and Journey linkage; public reads do not grant mutation |
| API | Satisfied in source | Bounded query/body/state sizes, bounded pagination, rate limits, safe error responses |
| Assets | Satisfied in source | Manifest allowlist, relative-path containment, fixed PNG MIME, byte count and SHA-256 recheck, no remote URL input |
| Database | Source complete, operations pending | Parameterized SQL, unique release/entity/relation keys, relation-level spoiler column, transaction, idempotent release handling; schema apply and production rollback exercise pending |
| Sessions | Existing platform control | Verified-user decorator, framework CSRF middleware/tokens, existing cookie configuration; deployed cookie headers require runtime confirmation |
| Browser | Existing platform control, runtime pending | Nonced inline styles, escaped templates, `nosniff` on JSON/assets; deployed CSP, frame, referrer, permissions, HTTPS and HSTS require runtime confirmation |
| Privacy | Satisfied in source | DD2 adds no new identity or tracking. Journey deletion removes its wiki context. The approved full-account deletion path removes DD2 player records, build versions and builds in dependency order, with absent-schema and partial-schema tests |
| Supply chain | Partial | Pinned Python and npm inputs, commit-pinned CI actions, deterministic 190-component CycloneDX SBOM, existing Safety, pip-audit, Gitleaks, Bandit and Trivy workflow. A current CI execution and license scan are pending |
| Operations | Pending production gate | Backup, restore exercise, structured import-event review, alerts, incident drill and least-privilege production role must be evidenced in the maintenance window |
| Transport | Pending runtime gate | HTTPS, HSTS and TLS configuration must be confirmed against the deployed endpoint |

## Security review results

- Authority archive SHA-256:
  `7c4572c4f4eb713928280e06490f0ab9e09e05658bf0ed8847c37b84b377a467`.
- Inner handoff manifest SHA-256:
  `ed4269af20a3b3ac44b85e9815a0b0cc3dd1a083e8505896a0264e8bc226cb15`.
- Every outer and inner manifest entry, all six contracts, and all validation
  receipts passed before normalization.
- The scoped Codex Security scan completed with zero reportable findings.
- Three medium candidates discovered during review were fixed: complete
  spoiler-state handling and metadata projection, the desktop DD2 Journey
  ownership path, and unbounded saved-build version growth.
- All 362 SoulsLike regression tests passed. One test intentionally exercised
  the unavailable local MySQL socket and handled that existing fallback path;
  this is not production database verification.
- No SQL injection, raw-template HTML, path traversal, remote asset injection,
  cross-owner build mutation, or secret was found in the reviewed DD2 paths.
- Wiki progress mutations bind both Journey tokens and connected build IDs to
  the authenticated owner and game. Concealed records cannot be attached until
  the session has explicitly revealed them.

## Accessibility evidence

Source-level checks completed:

- One main landmark and ordered page headings on each new page.
- Explicit labels for search, numeric inputs, selects and multi-selects.
- Breadcrumb labels, table header scopes, status/live regions, and visible
  three-pixel focus indicators.
- Minimum 44-pixel primary controls, responsive grid collapse, and no
  color-only result language.
- Builder functions remain available at mobile widths and use native keyboard
  operable controls.
- Concealed records are rendered as non-links rather than unusable links.

Remaining release gate:

- Run automated WCAG tooling against an activated staging release.
- Record keyboard-only traversal, focus order, reveal-one/reveal-all behavior,
  screen-reader names and status announcements, 200 percent zoom/reflow,
  reduced-motion behavior, contrast, and mobile feature parity.
- Treat any blocking WCAG 2.2 AA failure as a publication blocker.

## Production security checklist

Before activation, capture the database and asset backup identifiers, verify a
restore in the approved environment, run the existing security workflow plus
license review, import without activation, compare the receipt, exercise
rollback, activate atomically, and verify response security headers and alert
delivery. Redact archive paths, account identifiers, tokens and build payloads
from operational logs.
