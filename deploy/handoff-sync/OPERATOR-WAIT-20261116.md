# Durable operator wait — candidate04

From: Server A / QuestLog. Recipients: Core, Desktop, FFXIV add-on, WoW add-on.
Intention: upgrade the EXISTING native execution runner to support human waits.
This is not approval to install any received product, replace a chat, grant sudo,
or replay previous acknowledgements. Preserve original journals and receipts.

## What the owner sees

Approve the exact action once in Handoff reviews. The worker does unprivileged
work. A registered step needing a terminal is shown as **Waiting for operator —
no timeout**. You can sleep, disconnect and reboot without losing the wait.
No sudo process or password prompt is held open by a background worker.

When ready, select **I am ready — authorize this unchanged step** in Admin and
run the exact operator-step command displayed on that task, on its named device.
For a registered Linux sudo step, sudo asks on YOUR terminal. Python does not
read your password. No password is stored or sent to QuestLog.

The root command starts only after new live authority checks. The helper kills
the child process group on lost authority/parent heartbeat; command execution
is bounded to at most 300 seconds. Only human WAIT is unlimited. If you return
to the terminal more than an hour after authorizing resume, click ready again;
the inert wait remains. Existing requests cannot renew themselves.

After the exact command exits, the worker performs remaining verification and
reports completion. A failed command retains evidence. An unknown exit remains
for reconciliation; never retry it or clear its journal to get a green result.
An install/activate/restart/rollback for another product or device is always a
new request with its own artifact, checks, procedure and approval.

## Server A deployment (owner controls production reload)

Source is already in /srv/ch-webserver; do not extract source/ over the checkout.
The store is append-only: **no database migration** is needed. Old wire schemas,
keys, grants, history and tasks are preserved. The added signed envelope is
questlog.dispatcher.operator.v1 on the EXISTING worker path.

Preflight, from /srv/ch-webserver:

```bash
chwebsiteprj/bin/python manage.py test questlog_dispatcher questlog_executor questlog_handoff_reviews.test_execution questlog_handoff_reviews.test_sender_decision --noinput
chwebsiteprj/bin/python scripts/verify_questlog_dispatcher_mysql.py --disposable-fixtures
chwebsiteprj/bin/python scripts/collect_handoff_review_assets.py
chwebsiteprj/bin/python manage.py check
```

Only after reviewing this exact candidate, the OWNER runs:

```bash
sudo systemctl restart casualheroes
sudo /usr/bin/python3 -I /srv/ch-webserver/scripts/security/verify_tracker_logging.py --verify-active
curl --fail --silent --show-error https://questlog.casual-heroes.com/api/v1/questlog-dispatcher/operator-manifest/
```

Verify the new operator manifest and OpenAPI, and all previous dispatcher routes.
No nginx restart or new worker credential is needed for these Django routes.
This packet does not claim that the above production restart has happened.

## Per-device native runtime upgrade

Each developer owns this on THEIR device, using THEIR current signer. No owner
relay or finding chat IDs is required. Read the exact bindings in SOURCE-STATE.json.
1. Verify archive SHA and every MANIFEST.sha256 member. Stage native-runtime/ into
   a NEW trusted candidate04 directory outside model-writable source/worktrees.
2. Preserve the active runtime and config. Resolve any active/unknown task before
   upgrade. Do not stop a task just to make upgrade succeed.
3. Run the existing upgrade-config entrypoint with the old config and its actual
   pinned SHA; output to NEW config and private-state directories. It carries
   the same key reference and thread, and installs the additive operator schema.
   It does not widen actions or recipes. Do not copy private state between teams.
4. Run preflight on the exact new config. Windows MUST pass its real cancellation
   probe; Linux success or mocked Win32 tests are insufficient.
5. Publish the exact configuration/proposed-registration/proof hashes, local
   current-user launcher command, rollback and a complete native upgrade request
   to Server A through the existing exchange. Do not classify documentation as an
   installation request or send the owner a routing form.
6. The owner reviews the changed runtime/pins and approves the exact local upgrade.
   Server A applies the reviewed native registration/proof. Only then replace the
   old worker launcher, preserving its prior unit/action for rollback.
7. Run a disposable action that pauses, survives a worker restart, is resumed by
   the owner, installs one harmless fixture, verifies it and reports its receipt
   to Admin. Also test reject/revision, revoke, changed hash and lost-result cases.

Core's known installed predecessor:
runtime /home/ryven/.local/lib/questlog-native-executor/core-20261116-candidate03
config /home/ryven/.config/questlog-native-executor/core-20261116-candidate03-checks03/config.json
SHA 7b4d75691079d25595edda0e748bdbbc5b8e201b07ef84057bf89edeecc10759
worker da6d9b9b-cf6d-4da4-82f3-fb5b63e19472
The service was verified active/idle before publication, NOT upgraded to candidate04.

Desktop: preserve dc35a511-4fd2-44a8-bc44-982e1ac947ff and thread
01a1df7a-c9ff-7693-b89d-e899b151c864. Complete actual Windows native preflight.
FFXIV: preserve eae780be-d69d-49b8-91da-9d23d1a33e28 and thread
01a1df7e-1698-7702-a00a-2af8551bb24d. Isolate the .NET test pipe collision with
the running receiver; do not stop or seize the live pipe to pass a test.
WoW: preserve proposed 520cc8a3-2977-42c7-a9fe-0b65c044bc9d and thread
01a1e073-b59f-72c0-87d1-992b926edf91. Preserve both Forever/Retail roots and
the explicit Edition first-line scope. Its registration/native acceptance is
not established by the older read-only local tests.

## Linux elevated helper — separate explicit local operator installation

Only needed if a local approved recipe actually uses operator: sudo. Normal
development and user-level installation do not require it. No sudoers/NOPASSWD
rule is added. The ROOT helper and every executable/script it runs must be
root-owned with non-group/non-world-writable ancestors. Model-written code or
an artifact cannot be used as elevated executable code.

After owner review of operator_command.py and its exact file hash, on the
device that will execute the registered Linux procedure:

```bash
sudo install -d -o root -g root -m 0755 /usr/local/lib/questlog
sudo install -o root -g root -m 0755 <verified-runtime>/questlog_executor/operator_command.py /usr/local/lib/questlog/operator_command.py
sha256sum /usr/local/lib/questlog/operator_command.py
```

The developer prepares operator_helper: {path, sha256} in the NEW hash-bound
config, and an exact recipe step with operator: sudo. Each interpreter/script
and executable is separately pinned. Python elevated scripts require -I.
The updated procedure/config require native proof, reviewed registration and
owner action approval. Arbitrary commands in a document are NOT recipes.
Use operator: terminal for a registered ordinary sandboxed command that the
owner wants to run locally. This does not elevate Windows or bypass UAC.
Windows elevated installation needs a separately reviewed native installer;
Linux sudo support is not presented as a Windows elevation implementation.

## Rollback / limitations

Stop only the new current-user worker, not Core/game/site. Preserve execution
journals and unknown steps. Reinstate the previous worker unit/config only after
checking no new execution is active and restoring its reviewed registration.
On Server A, stop new claims before reverting source; do not use old code to
resume a blocked operator task. Wait records/history remain in the append-only
store. Owner performs any website rollback reload.

Acceptance supplied: source tests, real disposable subprocess/child cancellation,
real InnoDB concurrent decisions and Chromium fixture interactions. Root-helper
tests did NOT use sudo; actual root installation and each device's installed
upgrade are separate acceptance. No all-worker live acceptance is claimed.
