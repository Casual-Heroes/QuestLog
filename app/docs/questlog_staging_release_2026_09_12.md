# QuestLog private staging release review

Date: September 12, 2026

## Approved scope

This release candidate prepares a private staging environment for the QuestLog
application, CreatorOS, expanded game tools, and the disabled-by-default Warden
control plane. It does not activate user-facing agents, AI providers, role
execution, access-governance enforcement, or production deployment.

## Commit trail

- `16af601c` builds the guarded Warden agent control plane, passive monitoring,
  WebAuthn approvals, signed receipts, access governance, and focused tests.
- `adf0f425` builds the CreatorOS calendar, operating rhythm, ideas, workbench,
  sources, projects, review, and optional journey context.
- `95b878c0` integrates shared platform security, community and LFG workflows,
  game intelligence, regulation data, builders, and supporting tests.
- `22625c0b` adds isolated settings, fail-closed validation,
  service templates, private Nginx defaults, and the operations manual.
- `3152a1ed` prevents a clean staging clone from resolving static sources from
  the production checkout.

## Validation evidence

- Django configuration check completes with one pre-existing
  `admin_tools.W001` template-loader warning.
- Warden, WebAuthn, staging isolation, and no-em-dash checks: 142 passed.
- CreatorOS focused suite: 21 passed.
- New platform, security, matchup, persistence, and routing checks: 54 passed.
- Secret-pattern review found no private keys or common provider credential
  formats in the release candidate.
- Git whitespace validation passes after normalizing imported dataset line
  endings.
- The exact `3152a1ed` commit passes configuration-only staging isolation in a
  disposable checkout. It reports agents and role execution as disabled.
- `check --deploy` reports the existing `admin_tools.W001` warning and expected
  staging decisions for HSTS subdomains and preload. The disposable preflight
  also reports a weak-key warning because it intentionally uses a public test
  value rather than a deployment secret.

The restored historical application suite discovers 365 tests. It currently
reports 47 failures and 8 errors. Most failures are older source-string and UI
expectations that conflict with the current redesign. Several errors depend on
test database behavior that is not isolated from the legacy SQLAlchemy path.
These results are recorded as a staging acceptance backlog. They prevent
production promotion until triaged, updated, or fixed with evidence.

## Staging safety state

- Code root: `/srv/ch-webserver-staging`
- State root: `/var/lib/casualheroes-staging`
- Django database: `questlog_app_staging`
- Warden database: `warden_staging`
- Public Nginx access: denied by default
- AI provider credentials: prohibited
- User agents: disabled
- Role execution: disabled
- Access-governance enforcement: disabled
- Production data copying: prohibited

## Required acceptance work

1. Create the isolated checkout from the exact private commit.
2. Create separate staging-only database users and databases.
3. Install a protected staging environment file with independent secrets.
4. Run configuration and database isolation validation.
5. Review migration plans before applying additive staging schemas.
6. Run the full suite inside staging and classify every remaining failure.
7. Keep Nginx private and all agent execution flags disabled.
8. Record smoke-test evidence and obtain explicit approval before any production
   promotion.

Operational setup, troubleshooting, customer-support fields, rollback, and
passkey recovery are documented in
`app/docs/questlog_staging_warden_operations.md`.

## Host installation status

The private branch is published. Persistent installation is not active. The
current automation account cannot create `/srv/ch-webserver-staging`, read the
MariaDB administrative catalog, or install systemd and Nginx configuration
without an interactive administrator credential. The checked targets show no
installed staging Nginx site, and no staging service was activated.

An administrator must complete the filesystem and database creation steps in
the operations manual. After that, rerun both isolation checks before applying
schemas or starting Gunicorn. Do not install or start the Warden worker.

GitHub reported 31 dependency alerts on the default branch at push time: 2
critical, 16 high, 12 moderate, and 1 low. These alerts require private review
and remediation before production promotion.
