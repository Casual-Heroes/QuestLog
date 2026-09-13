# Production platform monitoring operations

## Scope

Production monitoring is deterministic Python and SQL. It captures only the
approved, redacted event catalog and can create immutable review cases. It does
not invoke an AI model or execute account, access, content, service, or network
changes.

The initial active lanes are traffic, security, and reliability. Routine route
sampling remains zero percent. HTTP 5xx responses, slow-request metadata,
approved authentication events, and approved authorization denials remain
eligible for capture.

## Enable

The production command requires root because it protects the environment file,
creates a root-only recovery dump, and restarts the web service. Database work
uses the scoped `warden` database account, never MySQL root.

```bash
sudo /srv/ch-webserver/deploy/bin/set-questlog-production-monitoring \
  --enable \
  --confirm ENABLE-ZERO-TOKEN-PRODUCTION-MONITORING
```

The command refuses activation unless:

- the environment is production;
- the database and account are exactly `warden`;
- the database password and endpoint are configured;
- the AI provider key is blank;
- user agents, role execution, and automated actions are disabled; and
- routine traffic sampling is zero percent.

Before changing a flag, it writes and validates a compressed dump under
`/var/backups/casualheroes/`, installs the additive Warden v3 schema, and creates
a production-only HMAC privacy key when one is not already present. If restart
or validation fails, the previous protected environment is restored and the
service is restarted with monitoring disabled. Additive schema is retained.

## Validate

```bash
sudo -u www-data /srv/ch-webserver/chwebsiteprj/bin/python \
  /srv/ch-webserver/manage.py validate_warden_production_monitoring
```

The command prints status and counts but never prints credentials, privacy
keys, raw identifiers, request bodies, response bodies, cookies, or event
attributes.

Review the read-only dashboard at:

```text
https://questlog.casual-heroes.com/admin/platform-monitoring/
```

## Emergency disable

```bash
sudo /srv/ch-webserver/deploy/bin/set-questlog-production-monitoring \
  --disable \
  --confirm DISABLE-PRODUCTION-MONITORING
```

Disabling leaves the privacy key, schema, and existing evidence intact. It turns
off event capture and observer evaluation, keeps routine sampling at zero, and
does not delete records.

## Review and support

An open review case means a deterministic threshold was reached. It is evidence
for a human decision, not proof of malicious intent. Monitoring cannot
acknowledge, dismiss, block, suspend, restart, or remediate.

For support, record the UTC time, lane, rule, case ID, count, and service health.
Do not copy secrets, cookies, raw IP addresses, tokens, request content, or
database rows into a ticket.
