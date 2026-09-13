# QuestLog staging, Warden operations, and support manual

## Purpose

This document explains the private QuestLog staging environment, the Warden
approval controls, deployment to production, troubleshooting, and customer
support. Staging exists to test code, schema changes, passkeys, approval
receipts, and failure handling without using production accounts or data.

Staging is not a copy of production. It has separate code, databases, users,
secrets, cookies, runtime directories, hostname, passkeys, and signing keys.

## Current activation state

The staging package is code-ready. It does not create DNS records, TLS
certificates, databases, database users, secrets, or system services merely by
being deployed. User-facing agents and role execution remain disabled.

The retired `/srv/ch-webserver-test` directory must remain offline. Build the
new environment at `/srv/ch-webserver-staging` from an approved private Git
commit or immutable release artifact.

## Components

| Component | Location | Responsibility |
| --- | --- | --- |
| Staging settings | `casualsite/settings_staging.py` | Fails closed on production names, shared databases, active agents, or unsafe paths |
| Isolation validator | `app/staging_validation.py` | Checks environment identity, databases, flags, paths, secrets, and env-file permissions |
| Validation command | `validate_staging_isolation` | Runs configuration checks and read-only database identity checks |
| Web service template | `deploy/systemd/casualheroes-staging.service` | Runs isolated staging Gunicorn with systemd hardening |
| Nginx template | `deploy/nginx/questlog-staging.conf` | Routes the staging hostname to its dedicated socket and denies public access by default |
| Environment template | `deploy/systemd/questlog-staging.env.example` | Lists required staging-only settings without secret values |
| Safe manage wrapper | `deploy/bin/questlog-staging-manage` | Forces every staging management command to use staging settings and environment |
| Secret preparation | `prepare_warden_staging_secrets` | Creates a protected receipt-signing key and one-time passkey bootstrap code |
| Warden schema installer | `ensure_warden_schema` | Installs or upgrades additive Warden tables on the selected Warden database |
| Offline recovery | `recover_warden_owner_passkeys` | Records a recovery incident and revokes inaccessible passkeys |

## Security boundaries

1. The staging hostname cannot be a production hostname.
2. Both database names and database users must contain `staging`.
3. The Django and Warden databases must be different.
4. Staging cannot run from `/srv/ch-webserver`.
5. Staging state cannot overlap production state or the code checkout.
6. User-facing agents, role execution, and access-governance enforcement must
   remain false during this phase.
7. AI provider credentials and production integration secrets must be blank.
8. Staging uses different session and CSRF cookie names from production.
9. Nginx denies all non-loopback access until an operator installs an approved
   private access rule.
10. No staging passkey, signing key, bootstrap code, or database credential is
    promoted to production.

## Data layout

Use these names unless the infrastructure owner approves alternatives:

```text
Code:             /srv/ch-webserver-staging
State:            /var/lib/casualheroes-staging
Logs:             /var/log/casualheroes-staging
Runtime socket:   /run/casualheroes-staging/casualheroes-staging.sock
Environment:      /etc/casual-heroes/questlog-staging.env
Django database:  questlog_app_staging
Warden database:  warden_staging
Hostname:         staging.questlog.casual-heroes.com
```

`QUESTLOG_STAGING_CODE_ROOT` must equal the actual checkout path. Django
refuses to start if `BASE_DIR` does not match it.

Never copy the production media directory or database into staging. Create
synthetic users and content. A future production-data sanitization pipeline
requires its own security review and approval.

## Database creation

Run database administration from a privileged local MySQL session. Generate
two unrelated random passwords outside shell history. Replace the sample
identifiers only if the names still contain `staging`.

After the isolated code preparer succeeds, the checked-in data preparer can
create the two empty databases, database-only users, independent generated
secrets, and protected environment file. It refuses existing targets, defaults
to a dry run, never prints a secret, and does not install schemas or activate a
service or agent:

```text
sudo /srv/ch-webserver-staging/deploy/bin/prepare-questlog-staging-data \
  --commit <approved-40-character-private-commit>

sudo /srv/ch-webserver-staging/deploy/bin/prepare-questlog-staging-data \
  --commit <approved-40-character-private-commit> \
  --db-admin-user <database-administrator> \
  --prompt-db-password \
  --apply
```

The prompt reads the database-administrator password from the terminal without
echoing it and stores it only in a root-owned temporary option file under
`/run`. The file is removed on exit. The password is never placed in a command
argument or shell history. A root-owned option file with mode `0400` or `0600`
may be supplied using `--mysql-defaults-file` instead. Do not use either
production application database account as the provisioner; those accounts
should remain restricted to their existing databases.

The equivalent SQL is retained below for recovery and auditing.

```sql
CREATE DATABASE questlog_app_staging
  CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE DATABASE warden_staging
  CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;

CREATE USER 'questlog_app_staging'@'localhost'
  IDENTIFIED BY '<staging-only-random-password>';
CREATE USER 'warden_staging'@'localhost'
  IDENTIFIED BY '<different-staging-only-random-password>';

GRANT ALL PRIVILEGES ON questlog_app_staging.*
  TO 'questlog_app_staging'@'localhost';
GRANT ALL PRIVILEGES ON warden_staging.*
  TO 'warden_staging'@'localhost';
```

Do not grant either account global privileges. Do not grant access to a
production database. After setup, verify grants using `SHOW GRANTS` for each
account.

## Code checkout and virtual environment

Deploy an approved private commit. Do not copy the dirty production working
directory.

The checked-in preparer validates its immutable commit and destination first.
It defaults to a dry run, refuses to overwrite an existing staging checkout,
and does not create databases, install services, configure Nginx, or enable an
agent. Review the dry run, then use its explicit apply mode:

```text
sudo /srv/ch-webserver/deploy/bin/prepare-questlog-staging-code \
  --commit <approved-40-character-private-commit> \
  --operator <deployment-user>

sudo /srv/ch-webserver/deploy/bin/prepare-questlog-staging-code \
  --commit <approved-40-character-private-commit> \
  --operator <deployment-user> \
  --apply
```

The private Git account used by the deployment user must already have read
access to the QuestLog repository. A failed build is preserved under
`/srv/questlog-staging-build.*` for review and deliberate cleanup.

The equivalent manual procedure is retained below for recovery and auditing.

```text
git clone <approved-private-repository> /srv/ch-webserver-staging
git -C /srv/ch-webserver-staging checkout <approved-commit>
python3 -m venv /srv/ch-webserver-staging/chwebsiteprj
/srv/ch-webserver-staging/chwebsiteprj/bin/pip install -r /srv/ch-webserver-staging/requirements.txt
```

Record the deployed commit before every rollout:

```text
git -C /srv/ch-webserver-staging rev-parse HEAD
```

## Environment and secrets

Copy the staging environment template to
`/etc/casual-heroes/questlog-staging.env`. Set owner `root:www-data`, mode
`0640`, and parent-directory access that permits the service to read the file.
The file cannot be group-writable or accessible to other users.

Generate independent staging values for:

- Django secret key
- internal service secret
- Fernet encryption key
- audit-log salt
- both database passwords
- Warden encryption master key
- observability HMAC key
- receipt-signing key
- one-time bootstrap code

Do not paste secrets into tickets, documentation, chat, command history, or Git.

For the Warden key and bootstrap code, run:

```text
sudo /srv/ch-webserver-staging/deploy/bin/questlog-staging-manage prepare_warden_staging_secrets \
  --signing-key-file /etc/casual-heroes/staging-secrets/warden-receipts.pem \
  --bootstrap-code-file /etc/casual-heroes/staging-secrets/passkey-bootstrap.txt \
  --confirm PRIVATE-STAGING
```

Put the printed signing-key path and bootstrap hash into the environment file.
The command does not print the bootstrap code. Retrieve it from the protected
file only when registering the first owner passkey.

## Preflight validation

Run every staging management command through the checked-in wrapper as the
`www-data` service account. This prevents an operator shell from silently
loading production settings:

```text
sudo -u www-data /srv/ch-webserver-staging/deploy/bin/questlog-staging-manage <command>
```

Run configuration-only validation before touching either database:

```text
sudo -u www-data /srv/ch-webserver-staging/deploy/bin/questlog-staging-manage validate_staging_isolation --skip-database
```

Then run the read-only database identity validation:

```text
sudo -u www-data /srv/ch-webserver-staging/deploy/bin/questlog-staging-manage validate_staging_isolation
```

Both commands must identify the staging hostname, code root, state root,
Django database, and Warden database. Stop immediately if any output names a
production resource.

## Schema and static installation

Review plans before making changes:

```text
sudo -u www-data /srv/ch-webserver-staging/deploy/bin/questlog-staging-manage check --deploy
sudo -u www-data /srv/ch-webserver-staging/deploy/bin/questlog-staging-manage showmigrations
sudo -u www-data /srv/ch-webserver-staging/deploy/bin/questlog-staging-manage migrate --plan
```

Back up both staging databases, then apply the reviewed changes:

```text
sudo -u www-data /srv/ch-webserver-staging/deploy/bin/questlog-staging-manage migrate
sudo -u www-data /srv/ch-webserver-staging/deploy/bin/questlog-staging-manage ensure_warden_schema
sudo -u www-data /srv/ch-webserver-staging/deploy/bin/questlog-staging-manage collectstatic --noinput
```

`ensure_warden_schema` uses `WARDEN_DB_*` through the SQLAlchemy connection.
The isolation validator must pass first.

## Service and Nginx installation

Install the systemd template as
`/etc/systemd/system/casualheroes-staging.service`. Install the Nginx template
as `/etc/nginx/sites-available/questlog-staging`.

Before enabling anything:

1. Verify the TLS certificate path.
2. Replace the Nginx loopback-only rule with an approved private access method
   if remote access is required.
3. Run `systemd-analyze security casualheroes-staging.service`.
4. Run `nginx -t`.
5. Confirm the production service and Nginx configuration were not changed.

Start only the staging service. Enable the Nginx site only after its access
restriction and certificate are valid. Do not install or enable the Warden
agent worker in this phase.

## Passkey enrollment and approval testing

Initially keep `WARDEN_WEBAUTHN_APPROVALS_AVAILABLE=false`. After the HTTPS
hostname and protected signing key are working, set it true and restart only
staging.

1. Sign in with the synthetic staging owner account.
2. Register the first passkey using the protected one-time bootstrap code.
3. Delete the bootstrap-code file after registration.
4. Use the first passkey to authorize a second passkey.
5. Store the two passkeys on separate authenticators or devices.
6. Confirm that revoking one requires a fresh passkey assertion.
7. Confirm that revoking the last active passkey is blocked.
8. Prepare a synthetic access proposal and approve it.
9. Verify that an approval and signed receipt are created.
10. Verify that no role is granted because role execution is false.
11. Retry the same challenge and confirm replay rejection.
12. Test an expired challenge and an incorrect origin.

## How Warden approval works

1. A human requests an exact action.
2. The server prepares an immutable proposal with a digest, target,
   preconditions, evidence, and expiration.
3. The browser requests a WebAuthn challenge bound to that proposal.
4. The passkey verifies the owner, relying-party ID, origin, user presence,
   user verification, and signature counter.
5. The server consumes the challenge once.
6. The server writes the approval and a chained Ed25519-signed receipt.
7. The server creates a short-lived, single-use execution permit.
8. The deterministic executor would re-read all state and preconditions before
   acting, but it cannot run while role execution is false.

The agent never approves, denies, grants, blocks, deletes, or changes access.
It may generate evidence or a proposal only. A human remains the authority.

## Promotion to production

Staging data is never promoted. Promote the tested commit and run the same
reviewed migrations against production.

1. Record the staging commit and acceptance-test results.
2. Confirm all Warden agent and execution flags are false.
3. Back up the production Django and Warden databases.
4. Verify backup restoration in a separate location when practical.
5. Deploy the exact tested commit to production.
6. Run `check --deploy`, `showmigrations`, and `migrate --plan` using production
   configuration.
7. Apply reviewed Django migrations.
8. Run `ensure_warden_schema` while every Warden feature remains disabled.
9. Collect static files and reload the production web service.
10. Run read-only smoke checks.
11. Generate new production receipt and bootstrap secrets.
12. Configure the exact production RP ID and HTTPS origin.
13. Register two new production passkeys.
14. Test proposal approval with role execution still false.
15. Approve any later activation as a separate change.

Never copy staging passkeys, signing keys, bootstrap hashes, cookies, database
passwords, or encrypted data into production.

## Rollback

Use feature flags first:

```text
WARDEN_USER_AGENTS_AVAILABLE=false
WARDEN_PLATFORM_OBSERVERS_AVAILABLE=false
WARDEN_ACCESS_REQUESTS_AVAILABLE=false
WARDEN_ACCESS_GOVERNANCE_ENFORCED=false
WARDEN_WEBAUTHN_APPROVALS_AVAILABLE=false
WARDEN_ROLE_EXECUTION_AVAILABLE=false
WARDEN_OBSERVABILITY_CAPTURE_ENABLED=false
WARDEN_TRAFFIC_CAPTURE_PERCENT=0
```

Then reload the affected service. If application rollback is needed, deploy
the previously recorded commit. Keep additive Warden tables unless a reviewed
data-recovery plan explicitly requires otherwise. Do not run destructive
schema rollback commands during an incident.

## Monitoring and logs

Useful sources include:

```text
journalctl -u casualheroes-staging.service
/var/log/casualheroes-staging/gunicorn-access.log
Nginx staging access and error logs
Warden event and receipt tables
Warden review case and case-state tables
```

Do not log or collect passkey assertions, access tokens, refresh tokens,
cookies, bootstrap codes, encryption keys, OAuth secrets, or raw user content.

The first platform observers are event-triggered and isolated to traffic,
security, or reliability metadata views. They do not poll, run on a schedule,
call an AI model, or execute a response. Keep
`WARDEN_PLATFORM_OBSERVERS_AVAILABLE=false` until the v3 schema, lane-view
grants, retention, capacity, and rollback checks are approved.

For support correlation, collect only:

- UTC timestamp
- user-visible error text
- HTTP status
- request or proposal identifier
- route name
- environment
- browser and operating-system family
- whether a passkey prompt appeared

## Customer support playbooks

### Agent unavailable

Expected symptoms include a disabled message or HTTP 503 response. Confirm the
customer has not lost work. Check `WARDEN_USER_AGENTS_AVAILABLE` and the paid
entitlement state. During this phase the correct state is false. Do not enable
the flag as a ticket workaround.

### Approval passkey does not appear

Confirm the user is an authorized Operations Center owner, the page uses the
exact HTTPS hostname, the browser supports WebAuthn, and the RP ID matches the
hostname. Ask whether the browser displayed a passkey prompt. Never ask for a
passkey export, PIN, private key, bootstrap code, or assertion payload.

### Origin or RP mismatch

Check `WARDEN_APPROVAL_ORIGIN`, `WARDEN_APPROVAL_RP_ID`, proxy host headers, and
the browser address bar. Do not broaden the RP ID or accept multiple origins as
a quick fix.

### Challenge expired or already used

Start a new approval ceremony. Challenges expire after five minutes and are
single-use. This is expected security behavior, not lost approval data.

### Signature-counter failure

Suspend approval attempts for that credential and escalate to security review.
Do not reset the stored counter. Determine whether the authenticator was
restored, cloned, replaced, or is reporting a zero-counter behavior.

### Cannot revoke a passkey

If only one active passkey remains, the system intentionally blocks online
revocation. Register a second passkey first. If every passkey is unavailable,
use the offline recovery procedure with a documented incident.

### Approval succeeded but access did not change

This is expected while `WARDEN_ROLE_EXECUTION_AVAILABLE=false`. Verify the
approval receipt and permit. Do not change the role manually unless a separate
approved support procedure authorizes it.

### Access request is missing

Check whether access requests are enabled, whether the requester used their own
account, whether an open request already exists, and whether the request
expired. Request reasons are encrypted. Do not query or expose another user's
reason outside authorized support access.

### Staging returns 403

Check the Nginx allowlist or private-access gateway first. A default deny is
intentional. Then check owner authorization and CSRF. Do not remove private
access restrictions to diagnose a single customer issue.

### Staging returns 500

Check the staging service journal, database connectivity, environment-file
permissions, missing state directories, unapplied migrations, and static-file
collection. Run `validate_staging_isolation` before restarting.

## Offline passkey recovery

Use recovery only when all active owner passkeys are unavailable.

1. Open and approve a security incident or change ticket.
2. Generate a new random bootstrap code and calculate its SHA-256 hash without
   exposing the code.
3. Stop approval activity for the affected owner.
4. Run `recover_warden_owner_passkeys` with the owner ID, ticket reference, new
   hash, and exact confirmation phrase.
5. Have a separate operator configure the new hash.
6. Restart only the affected environment.
7. Register two new passkeys.
8. Remove the bootstrap code and clear the bootstrap hash after successful
   enrollment.
9. Review the recovery incident and credential state events.

The recovery command does not edit environment settings. There is no online
password, TOTP, agent, or support-agent bypass.

## Incident severity

| Severity | Example | Initial action |
| --- | --- | --- |
| Critical | Production data exposure, cross-user data, key compromise, unauthorized role execution | Disable the affected feature, preserve evidence, notify security owner immediately |
| High | Repeated signature-counter failures, approval for wrong target, production resource visible in staging | Stop the workflow, isolate the service, open security incident |
| Medium | Staging outage, failed migration, repeated 500 response without data exposure | Keep staging private, collect identifiers, investigate before retry |
| Low | Copy issue, expected expired challenge, browser compatibility question | Explain behavior and document resolution |

## Support boundaries

Support personnel may explain behavior, collect safe diagnostics, and route an
incident. They cannot approve proposals, bypass passkeys, reset counters,
change entitlements, enable agents, expose encrypted request reasons, or handle
customer authentication secrets. Every state-changing security action requires
the approved human workflow.

## Routine maintenance

- Review dependency and Django security updates monthly.
- Test database backups and restore procedures quarterly.
- Review owner passkeys quarterly and after staff changes.
- Rotate receipt-signing keys under a documented key-rotation procedure.
- Review Warden feature flags after every deployment.
- Review staging access rules monthly.
- Remove synthetic customer data when no longer required.
- Keep staging stopped when it is not actively used if continuous availability
  is unnecessary.

## Definition of ready for production

Production readiness requires all of the following:

- Staging isolation validator passes with database checks.
- Automated Warden and staging tests pass.
- Django deployment check is reviewed.
- Staging hostname and access controls work.
- Two staging passkeys are registered.
- Replay, expiration, origin, revocation, and recovery tests pass.
- Signed receipts verify independently.
- Role execution and agents remain disabled.
- Backup and rollback procedures are tested.
- The exact commit is recorded.
- A human approves the production change window.
