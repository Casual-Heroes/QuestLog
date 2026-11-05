# Error-log sanitizer: implementation and operator review

Prepared 2026-11-04. Implemented in source; **not installed, restarted or
live-verified**. Review with `logging-redaction-operator.md` as one release unit.
No write registration, credential, private build or Tracker audit changes.

## Boundary and diagnostics

Django console/root/development-server formatting sanitizes complete messages and
tracebacks. Gunicorn wraps its selected access/error handlers after logging setup,
including file, stderr and configured syslog. The fallback formatter before Django
initialization is protected. Frames, exception classes, severity, safe paths and
correlation IDs survive. Relative/absolute queries/fragments, nested URL encoding,
credential fields and cookies do not. Broken formatting emits safe failure metadata
instead of logging's raw-record fallback. Only logging copies are transformed.

nginx sends errors to a private Unix datagram socket. A socket-activated
DynamicUser service sanitizes packets before JSON journal persistence. No raw
spool, remote listener, arbitrary destination or application/database access is
added. Socket writes are restricted to root/www-data. The installed package is
root-owned, isolated and stdlib-only. Tracker's transactional database audits
remain unchanged. Its rejection log uses `reason` to retain trusted error categories
without confusing them with secret authorization `code` values.

The main-context nginx change covers every host sharing this master, including
pre-vhost failures. It does not change routing, TLS, trusted-IP headers, SSE or
nginx lifecycle commands. Inspect ALL effective overrides and downstream sinks.

### Automatic raw duplicate and outage behavior

Matching-version references: [nginx file-logger fallback](https://github.com/nginx/nginx/blob/release-1.22.1/src/core/ngx_log.c)
and [nginx nonblocking syslog transport](https://github.com/nginx/nginx/blob/release-1.22.1/src/core/ngx_syslog.c).

nginx 1.22 automatically creates a default file logger with a syslog-only main
configuration. The candidate explicitly supplies a null-device file sink to
prevent that raw duplicate/stderr redirection, **plus the actual error stream to
the sanitizer**. This is not disabling diagnostics: normal failures are retained
in the sanitized journal. Never deploy the null-device directive by itself.

Datagrams are nonblocking, best effort, not a lossless audit transport. A socket
queue buffers bounded events across receiver restarts; prolonged outage/overflow
can lose diagnostics but must not stall HTTP or fall back to raw files. Monitor
service/socket health, sanitizer_ready/sanitizer_failed, truncation events,
restarts, journald drops and periodic synthetic delivery probes. Service=active
alone is not proof of delivery. Existing database audits remain authoritative.

Bounds: 64 KiB packet, metadata-only truncated packet, 128 KiB decoded message,
eight decoding passes, 96 MiB/16-task service bounds. JSON escapes control
characters. Journald rate limit is explicitly 10000 events per 30 seconds;
retention remains existing journal policy, not a new 180-day guarantee. Arbitrary
print output/external collectors are not magically protected; forbid raw request
payloads at call sites and inspect effective handlers. Historical logs are not
rewritten or erased.

## Tests

Validation receipt: 305 scoped tests passed with the isolated nginx/socket gate
enabled, plus focused tests after the last encoded-JSON refinement. Python syntax,
systemd unit verification and diff whitespace passed; systemd emitted an unrelated
existing amptasks KillMode warning. The independent review's encoded-delimiter,
double-slash, sink-failure and overlapping-scan findings were reproduced and
covered by regressions. Production installation, effective runtime sink coverage,
owner reload and public-path acceptance remain unverified. No commit or push.

```bash
PYTHONPYCACHEPREFIX=/tmp/questlog-pycache chwebsiteprj/bin/python -m unittest app.alfador_tracker.test_error_logging -v
QUESTLOG_TEST_NGINX_LOGGING=1 PYTHONPYCACHEPREFIX=/tmp/questlog-pycache chwebsiteprj/bin/python -m unittest app.alfador_tracker.test_error_logging -v
```

The explicit integration run uses a disposable nginx/ephemeral loopback port,
synthetic socket activation, real upstream 502s, receiver outage/restart and
queued events. It verifies that raw triggers exist only in memory, safe failure
details survive, HTTP does not block and no raw fallback appears. It never reads
real logs or issues credentials.

## Operator staging, after review

### One-command installation

The owner explicitly approved installation. The agent's host privilege check
returned `sudo: a password is required`; no privileged installation was possible.
Run this locally on Server A (enter the sudo password only in your terminal):

```bash
sudo /usr/bin/python3 -I /srv/ch-webserver/scripts/security/install_tracker_logging.py --install
```

This consolidates the staging steps below: private backups, narrow configuration
edits, source/package/unit installation, nginx/systemd validation and startup of
ONLY the new sanitizer socket/service with a synthetic sanitized journal receipt.
It does NOT reload/restart existing nginx or casualheroes, enable build-write,
mint tokens or edit player data. It prints the owner-run activation commands only
after successful installation. Keep the existing-service reload/restart and
all-sink acceptance gates separate.

The installer preserves normal file ownership/mode/ACL metadata, rejects special
mode bits/capabilities and ambiguous existing managed files, checks source paths,
and refuses unexpected non-logging service arguments. Changed files are backed
up under a root-only /var/backups/questlog-logging-* directory. It compares current
file content before replacing it; concurrent edits are not intentionally replaced.
This is not a filesystem-wide lock against arbitrary concurrent root editors;
keep configuration maintenance exclusive while running it.

The currently glob-loaded historical QuestLog backup vhost is preserved, not
deleted/disabled; only its access-log format is protected too. Unexpected layouts
stop installation for review. On failure the installer attempts all applicable
configuration restores and refreshes systemd metadata, records rollback issues,
and may leave the new diagnostic receiver installed/running to avoid removing a
socket dependency. It never falls back to raw logging or stops existing workers.
Consult the private receipt if the result is failed rather than installed.

Twelve rootless installer tests passed, including concurrent-edit guards, service
argument preservation, receiver receipt checks and rollback continuation. Actual
privileged installation is not claimed by those tests or this document.

Installer recovery, 2026-11-04: the first owner-run attempt started the sanitizer
but failed verification because this server rejects Python's ISO timestamp form
in journalctl --since. The probe now uses epoch syntax, confirmed accepted by the
deployed journalctl with a zero-entry query. Fourteen installer tests pass. Failed
receipts/output now retain a safe failure stage and reason instead of only a
backup label. Keep the existing private backup; retry the same installer command.
The sanitizer need not be stopped, and production reload remains a separate step.

### Manual alternative

Use existing access-log inspection/backup instructions too. Do not paste full
configuration or log contents into chat. Stop on errors or an existing destination
and review it instead of overwriting a different deployment.

```bash
cd /srv/ch-webserver
set -euo pipefail
error_logging_backup=$(sudo mktemp -d /root/questlog-error-logging.XXXXXXXX)
sudo chmod 700 "$error_logging_backup"
sudo cp -pL /etc/nginx/nginx.conf "$error_logging_backup/nginx.conf"
sudo test ! -e /etc/nginx/questlog-error-logging.conf
sudo test ! -e /etc/systemd/system/questlog-error-sanitizer.service
sudo test ! -e /etc/systemd/system/questlog-error-sanitizer.socket
sudo test ! -e /etc/systemd/system/nginx.service.d/90-error-sanitizer.conf
sudo test ! -e /usr/local/lib/questlog-log-sanitizer
sudo install -d -o root -g root -m 0755 /usr/local/lib/questlog-log-sanitizer/app
sudo install -o root -g root -m 0644 app/__init__.py /usr/local/lib/questlog-log-sanitizer/app/__init__.py
sudo install -o root -g root -m 0644 app/security_logging.py /usr/local/lib/questlog-log-sanitizer/app/security_logging.py
sudo install -o root -g root -m 0644 app/nginx_error_sanitizer.py /usr/local/lib/questlog-log-sanitizer/app/nginx_error_sanitizer.py
sudo install -o root -g root -m 0644 deploy/systemd/questlog-error-sanitizer.service /etc/systemd/system/questlog-error-sanitizer.service
sudo install -o root -g root -m 0644 deploy/systemd/questlog-error-sanitizer.socket /etc/systemd/system/questlog-error-sanitizer.socket
sudo install -d -o root -g root -m 0755 /etc/systemd/system/nginx.service.d
sudo install -o root -g root -m 0644 deploy/systemd/nginx-error-sanitizer.conf /etc/systemd/system/nginx.service.d/90-error-sanitizer.conf
sudo install -o root -g root -m 0644 deploy/alfador-tracker/nginx-error-logging.conf /etc/nginx/questlog-error-logging.conf
sudo systemd-analyze verify /etc/systemd/system/questlog-error-sanitizer.service /etc/systemd/system/questlog-error-sanitizer.socket /lib/systemd/system/nginx.service
```

Review app/__init__.py: it must remain the inspected inert package initializer.
Do not import Django, .env, database or application startup into this isolated
package. Confirm installed bytes match the reviewed source; later /srv edits do
not update the installed copy. Do not broaden /srv permissions for DynamicUser.

## Operator activation, not performed by the agent

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now questlog-error-sanitizer.socket
sudo systemctl start questlog-error-sanitizer.service
sudo systemctl is-active questlog-error-sanitizer.socket questlog-error-sanitizer.service
sudo stat -c '%U %G %a %n' /run/questlog-error-sanitizer/nginx.sock
sudoedit /etc/nginx/nginx.conf
```

Expected socket: root/www-data 660. Replace the main-context existing
`error_log /var/log/nginx/error.log;` directive with this include, not an additional
logger leaving the raw sink enabled:

```nginx
include /etc/nginx/questlog-error-logging.conf;
```

Inspect `sudo nginx -T` locally for every overriding/duplicate main/http/server/
location error_log and access_log destination. Route relevant errors through
the reviewed receiver, preserving unrelated configuration. Then, with the access
half installed and both halves reviewed:

```bash
sudo /usr/sbin/nginx -t
sudo systemctl reload nginx
sudo systemctl restart casualheroes
sudo systemctl is-active nginx casualheroes questlog-error-sanitizer.service
```

Verify old nginx workers have drained before declaring redaction complete;
long-lived streams may delay this. Do not forcibly terminate them without owner
approval. Verify effective Gunicorn handlers and every collector. Source code
and a successful reload alone do not establish production protection.

## Acceptance and rollback

After the owner reloads nginx and restarts casualheroes, run the consolidated
root acceptance command (it does not restart either service):

```bash
sudo /usr/bin/python3 -I /srv/ch-webserver/scripts/security/verify_tracker_logging.py --verify-active --enable-build-write
```

It checks loaded service arguments, worker drain, effective error sinks, distinct
origin HTTP/HTTPS and public HTTPS receipts, bounded newly appended access/error
logs, bounded service journals, a sanitized receiver receipt and public smoke
routes. No historical log contents are displayed. Rotation/high volume/missing
receipts or leaked synthetic markers fail closed. Root is needed only for the
private logs and journal; no broad log permission changes are made.

Only after verification passes, the optional enable flag invokes the operator
`allow-build-write --confirm-log-redaction` action. Under a client-row lock it
changes only allowed scopes and timestamp, preserving current owners, enabled
state, minimum app version and existing grants. It refuses a disabled client,
requires the existing nonempty owner allowlist, records an audit and confirms the
public manifest. No account/build/Journey mutation or credential issuance occurs.
Fresh explicit Desktop browser consent remains mandatory. Omit enable-build-write
to verify only. If registration succeeds but public confirmation fails, the receipt
warns registration may have changed; inspect status rather than blindly retrying.

Run distinct HTTP/HTTPS access probes with origin receipts. Deliver a nonsecret
receiver probe and find its sanitized journal receipt. Check controlled upstream,
CSRF/referrer and malformed-protocol paths with synthetic values (isolated harness
first), all sinks and ordinary public home/login/registration/game/discovery/
Tracker flows. Quiet checks only: no raw log dumps. Missing/unreadable receipts
are unverified, not passing. Writes remain unavailable until all gates pass.

Restore exact backed-up configuration before stopping the receiver, since old
workers may still need its socket. A rollback restoring raw logs must be reported
to the owner. Keep write registration unavailable and do not delete historical
logs or backups.

```bash
sudo cp -p -- "$error_logging_backup/nginx.conf" /etc/nginx/nginx.conf
sudo /usr/sbin/nginx -t
sudo systemctl reload nginx
```

After old workers drain, move ONLY the new nginx dependency drop-in to the private
backup, daemon-reload, then stop the receiver service/socket. Restore prior
Gunicorn logging configuration and restart only by the operator if required.
Installed package/unit files can remain inert until separately reviewed cleanup.
This rollback changes neither scope registrations nor user data.
