# QuestLog logging redaction: operator preparation

Prepared 2026-11-04. **Combined logging candidate, not deployed or permission
to enable build writes.** This file covers access logs; `error-log-sanitizer.md`
contains the implemented error-stream half and its operator commands.
No /etc files, running services or registration were
changed while preparing this document. Operator reloads/restarts are separate.

Initial access-candidate validation: 54 Tracker tests passed, including four
access-format and service-command tests. Combined error-stream validation is in
the companion handoff. All eight Bash command blocks passed `bash -n`;
scoped secret guard and `git diff --check` passed. Actual nginx/systemd syntax,
effective runtime configuration, public smoke checks and all-sink sentinel tests
remain operator/live gates. No claim of complete vulnerability remediation.

## Confirmed boundary and remaining decision

The inspected nginx configuration inherits default combined access logging for
both QuestLog server blocks. The readable Gunicorn unit enables access logging
without selecting the existing safe configuration. Authorization queries and
referrers can therefore reach access files. Path-only formatting removes those
fields without changing HTTP routing, authentication, ownership, CSP or headers.

There are separate error sinks: nginx adds raw requests/referrers to HTTP errors;
Gunicorn can log parser exception values and request URIs; Django exception/CSRF
logging can include rejected referrers and nested or relative authorization URLs.
The access changes below alone do NOT close those paths. Merely raising log severity is not
redaction. Do not discard error logs or remove security audits to pass a test.

The companion implementation sanitizes **before persistent storage**, retaining
safe error/category/correlation metadata. Review that handoff's pre-vhost coverage,
nginx default-file trap, receiver outage semantics and exact installation steps.
Both halves must be installed and verified together. Historical log exposure has not been assessed;
do not copy existing logs to chat, Git, an AI service or an unrestricted backup.

## Exact candidate changes

1. Install `nginx-http-logging.conf` under nginx's existing http-context conf.d
   include. It references the existing `questlog_no_query` format definition.
2. In **both** existing HTTP and HTTPS QuestLog `server {}` blocks add:

```nginx
access_log /var/log/nginx/access.log questlog_no_query;
```

Do not add a second directive if that server already has an access_log: replace
its format selection instead. Preserve all proxy directives, trusted-client-IP
headers, SSE/Stream Arena/download locations and Django-owned security headers.
No new locations or routes are necessary. Protecting Tracker prefixes alone
misses the `/login/?next=...` part of sign-in and cross-route referrers.

3. Install `casualheroes-access-logging.conf` as a dedicated systemd drop-in.
   It preserves the inspected command arguments and adds only
   `--config /srv/ch-webserver/deploy/gunicorn_security.conf.py`.
   Do not replace the whole service or reuse an unrelated override file.

The new nginx format omits raw request, args, query, referrer, authorization,
cookie and response Location fields. Gunicorn uses `%(U)s`, not `%(r)s`, `%(q)s`,
`%(f)s`, or arbitrary header atoms. Status, method, path, protocol, bytes and
operational timestamps remain available. Existing log files and rotation paths
are unchanged. The normal nginx wildcard rotation already covers access.log.

## Operator commands: backup and inspect

Run locally on Server A. Do not paste full service/config output into chat.
These commands are preparation; they do not restart anything.

```bash
cd /srv/ch-webserver
set -e
sudo systemctl cat casualheroes
sudo systemctl show casualheroes --property=ExecStart --value
sudo /usr/sbin/nginx -T
```

Inspect for extra access_log/error_log destinations, logging overrides, duplicate
format definitions, other sites sharing this Gunicorn service, existing
`--config`/`-c` arguments and `GUNICORN_CMD_ARGS`/logconfig overrides. The readable
unit was inspected, not proven to be the effective running invocation. If it
differs from the candidate, stop and adapt the drop-in while preserving it.

Create a private backup outside nginx's glob-included directories:

```bash
logging_backup=$(sudo mktemp -d /root/questlog-logging.XXXXXXXX)
sudo chmod 700 "$logging_backup"
logging_vhost=$(readlink -e /etc/nginx/sites-enabled/questlog.casual-heroes.com)
test -n "$logging_vhost"
sudo cp -pL -- "$logging_vhost" "$logging_backup/questlog-vhost.contents"
sudo cp -a /etc/systemd/system/casualheroes.service "$logging_backup/casualheroes.service"
```

Keep `$logging_backup` and `$logging_vhost` in this shell for rollback. The backup
copies resolved file contents, not a symlink to a file that will be edited.
Rollback verifies that the enabled path still resolves to the same target and
restores its contents without replacing any existing symlink.
Do not put backup files in `sites-enabled`
or files ending `.conf` in conf.d: nginx can load them as extra configuration.
If either destination below already exists, back it up in this private directory
and review it before replacing it. The rollback below assumes they were new.

## Operator commands: stage configuration

```bash
sudo test ! -e /etc/nginx/conf.d/questlog-log-format.conf
sudo test ! -e /etc/systemd/system/casualheroes.service.d/90-access-logging.conf
sudo install -o root -g root -m 0644 deploy/alfador-tracker/nginx-http-logging.conf /etc/nginx/conf.d/questlog-log-format.conf
sudoedit /etc/nginx/sites-enabled/questlog.casual-heroes.com
sudo install -d -o root -g root -m 0755 /etc/systemd/system/casualheroes.service.d
sudo install -o root -g root -m 0644 deploy/systemd/casualheroes-access-logging.conf /etc/systemd/system/casualheroes.service.d/90-access-logging.conf
sudo /usr/sbin/nginx -t
sudo systemd-analyze verify /etc/systemd/system/casualheroes.service
```

In sudoedit add the access_log directive shown above to each of the two existing
server blocks. Leave the rest unchanged. Review syntax errors locally; do not
continue on failure. Verify www-data can traverse/read the repository and config
using existing service permissions; do not broadly chmod/chown the checkout.

## Operator activation: only after complete candidate review

**Do not execute these or enable write registration before owner review and
the companion error-stream staging/acceptance gates.** Both halves are required.

```bash
sudo systemctl daemon-reload
sudo /usr/sbin/nginx -t
sudo systemctl reload nginx
sudo systemctl restart casualheroes
sudo systemctl is-active nginx casualheroes
```

The new Gunicorn argument needs a new master invocation; HUP alone does not
install an altered ExecStart. Verify effective configuration after reload, not
just repository files. An nginx reload is not a QuestLog application restart.

## Synthetic access-log acceptance, after operator activation

Use nonsecret markers only; no bearer, cookie jar or authorization code.

```bash
probe_id=$(date -u +%Y%m%dT%H%M%S)-$$
probe_https_path="/alfador-tracker/log-probe-https-$probe_id/"
probe_http_path="/alfador-tracker/log-probe-http-$probe_id/"
probe_query="QL_QUERY_$probe_id"
probe_referrer="QL_REFERRER_$probe_id"
curl --silent --show-error --output /dev/null --write-out 'HTTPS status: %{http_code}\n' --referer "https://example.invalid/?note=$probe_referrer" "https://questlog.casual-heroes.com$probe_https_path?redaction_probe=$probe_query"
curl --silent --show-error --output /dev/null --write-out 'HTTP status: %{http_code}\n' --referer "https://example.invalid/?note=$probe_referrer" "http://questlog.casual-heroes.com$probe_http_path?redaction_probe=$probe_query"
```

Expected: HTTPS unknown path 404 and HTTP 301 redirect, without following it.
Check for Cloudflare-generated responses: BOTH distinct paths must appear in the
nginx origin access file, and the HTTPS path must appear in Gunicorn. If Cloudflare
redirects HTTP before the origin, the HTTP gate remains unverified, not passed.
An absence of query text without origin receipts proves nothing. After any
configured logging buffers flush, use quiet checks (do not print matching lines):

```bash
if ! sudo grep -F -q -- "$probe_https_path" /var/log/nginx/access.log; then
    echo 'FAIL: nginx HTTPS receipt missing or unreadable'
elif ! sudo grep -F -q -- "$probe_http_path" /var/log/nginx/access.log; then
    echo 'FAIL: nginx HTTP receipt missing or unreadable'
elif ! sudo grep -F -q -- "$probe_https_path" /srv/ch-webserver/logs/gunicorn_access.log; then
    echo 'FAIL: Gunicorn receipt missing or unreadable'
elif sudo grep -F -q -e "$probe_query" -e "$probe_referrer" /var/log/nginx/access.log /srv/ch-webserver/logs/gunicorn_access.log; then
    echo 'FAIL: sentinel leaked into access logs'
else
    grep_status=$?
    if [ "$grep_status" -eq 1 ]; then
        echo 'PASS: origin receipts present and access-log sentinels absent'
    else
        echo 'FAIL: log scan failed'
    fi
fi
```

The HTTP redirect ends at nginx and should not produce a second Gunicorn receipt.
An unreadable file or failed curl is not a passing check. Also test normal home,
login, registration, game pages and both manifests through the public host.
Use a separate reviewed harness for forced upstream errors, malformed requests,
CSRF/referrer rejection and nested/encoded login next values. Access checks alone
do not verify stderr/journal, nginx errors, Django handlers or other collectors.

Only after ALL sinks and site behavior pass, inspect the current registration:

```bash
chwebsiteprj/bin/python manage.py manage_alfador_tracker status
```

Write registration is a separate approved step, not a command in this logging
handoff. Prepare its exact configure command from the then-current status and
include every approved owner ID; configure replaces the list rather than merging.
Fresh Desktop consent is still required; registration does not upgrade old grants.
No token generation belongs here.

## Rollback

For newly added destinations only, move them out of included directories rather
than deleting them. Do not remove unrelated overrides. If a destination replaced
an older file, restore that exact saved file instead.

```bash
test "$(readlink -e /etc/nginx/sites-enabled/questlog.casual-heroes.com)" = "$logging_vhost"
sudo cp -p -- "$logging_backup/questlog-vhost.contents" "$logging_vhost"
sudo mv /etc/nginx/conf.d/questlog-log-format.conf "$logging_backup/reverted-http-logging.conf"
sudo mv /etc/systemd/system/casualheroes.service.d/90-access-logging.conf "$logging_backup/reverted-access-logging.conf"
sudo /usr/sbin/nginx -t
sudo systemctl daemon-reload
sudo systemctl reload nginx
sudo systemctl restart casualheroes
```

Rollback may restore unsafe access logging: keep writes unavailable until logging
is repaired. Disabling registration is separate from rolling back configuration;
do not claim rollback restores secrecy of older logs or revives revoked grants.
