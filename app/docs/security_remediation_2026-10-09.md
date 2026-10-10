# Security remediation log - 2026-10-09

Scope was limited to the seven validated findings from the October security
review. Source changes are committed and pushed on
`feat/community-platform-polish` at `23a97f44`.

## Remediations

1. Retired Matrix and Matrix-backed QuestChat code, routes, templates, models,
   configuration, and documentation were removed. The destructive production
   cleanup remains in `purge_matrix_legacy` and requires an explicit confirmation.
2. Listener keys and authorization codes now use one-way SHA-256 lookup digests.
   Webhook credentials use the existing Fernet storage boundary and are write-only
   in owner and administrator responses.
3. Animated GIF processing limits frame count, decoded pixels, decoded-memory
   estimate, and duration while preserving normal animated uploads.
4. Rate limits and security logging use an nginx-overwritten client address.
   Cloudflare addresses are accepted only from Cloudflare's published proxy ranges.
5. Security CI is fail-closed, scanner versions are pinned, third-party actions
   are pinned to immutable commits, and reports upload with `if: always()`.
6. Stream Arena command ingestion requires a session-scoped, revocable token
   before normalization or database writes.
7. Warden database configuration defaults to the least-privilege `warden`
   account and refuses to start when configured as `root`.

## Validation

- Django focused security and regression suite: 198 passed.
- Django complete application suite: 1,506 passed.
- Bandit high-severity/high-confidence scan: no findings.
- pip-audit: no known dependency vulnerabilities.
- Safety: no known dependency vulnerabilities.
- Python compilation, Django checks, template compilation, workflow YAML parsing,
  and Meld JavaScript syntax validation passed.
- Existing unrelated Django warning: `admin_tools.W001`.

## Production transition

- Static collection completed: 8 copied, 7,506 unchanged.
- Credential migration preview: 12 listener keys and 12 webhook credentials.
- Matrix purge preview: 30 dedicated legacy tables, 8 shared legacy columns,
  6,268 Matrix bridge-queue rows, and 1,987 Matrix bridge-map rows.
- Database mutation was deliberately not run while old Gunicorn workers remained
  active. This operator account cannot stop/restart services or reload nginx;
  systemd requires interactive administrator authentication.

An administrator must perform one controlled maintenance transition:

```bash
systemctl stop questlog-stream-arena-youtube questlog-stream-arena casualheroes
cd /srv/ch-webserver
DJANGO_SETTINGS_MODULE=casualsite.settings ./chwebsiteprj/bin/python manage.py harden_stored_secrets --apply
DJANGO_SETTINGS_MODULE=casualsite.settings ./chwebsiteprj/bin/python manage.py purge_matrix_legacy --apply --confirm PURGE-MATRIX
nginx -t
systemctl reload nginx
systemctl start casualheroes questlog-stream-arena questlog-stream-arena-youtube
```

Afterward, both management commands must report zero pending changes, all three
services must be active, and the public landing page plus Stream Arena health
endpoint must return successfully.
