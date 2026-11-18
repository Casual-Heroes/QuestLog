# Native execution runners — Server A, Core, Desktop, FFXIV and WoW

From: Server A / QuestLog
Recipients: Server B/Core, Windows Desktop, FFXIV add-on, WoW add-on
Purpose: install the supplied native worker runtime after exact local configuration, native preflight and owner approval. Do not implement a replacement runner.

## Candidate03 correction and recovery of prior approvals

Candidate02's Windows preflight was blocked by an unsupported custom output cap.
Candidate03 omits that optional cap on Windows, keeps the named restricted sandbox,
and bounds retained output locally. It does not retry a possibly launched command.
The Windows backend also lacks buffered-command termination through the RPC route:
each private app-server now belongs to its own unnamed kill-on-close Windows job.
Native preflight must demonstrate that closing that controller kills its delayed
child before a late write. The sandbox, network restrictions and keys are unchanged.
Windows native success is NOT established by Linux or mocked Win32 tests.

Primary implementation references:
https://github.com/openai/codex/blob/main/codex-rs/app-server/src/command_exec.rs
https://learn.microsoft.com/en-us/windows/win32/procthread/job-objects

Existing installation/update approvals without task bindings are retained as
approved historical decisions, not executable instructions. Admin now identifies
them as approved/not queued. New execution approvals fail closed until the exact
task, matching worker, native verification and procedure exist. Do not ask the
owner to type check names or approve a generic setup document again. These source
and setup packets are developer instructions, not installable action requests.

If an existing candidate02 configuration was already prepared, preserve it and
stage native-runtime from this packet in a NEW trusted candidate03 directory.
Use the included `upgrade-config` to carry its exact identity, existing keys,
checks, artifact mappings and procedures into the new runtime. It refuses an
active old native journal, preserves old evidence and clears old verification;
it does not register, install, start a worker or widen its allowed actions.

```text
python -I -B <new-runtime>/scripts/run_questlog_executor.py upgrade-config --old-config <exact-existing-config.json> --old-sha256 <verified-old-config-sha256> --output <new-config-directory> --state <new-private-state-directory> --preflight
```

The resulting exact config/registration/proof hashes belong in a revised complete
execution request. Existing approvals cannot silently cover changed executable
bytes, scope or expiry. Preserve the earlier decisions and explain only the changed
details in that new request. Never install superseded duplicates to satisfy a count.

## What is now implemented

The packet contains the actual execution engine, not another implementation request.
An approved source task resumes its registered thread with OS-enforced worktree
permissions, then runs independent, pinned checks. Deployment does not ask a model
to run a shell: a separately approved procedure uses typed command execution in
its own restricted process. File installation, verification and recoverable rollback
are included. Product-specific deployment wrappers can be registered by exact hash.
There is deliberately no generic administrator shell or automatic production restart.

Owner approval -> durable claim -> fresh authority -> exact thread or procedure ->
independent checks -> delivered result -> Admin completion. A candidate for another
device creates a NEW pending request, not inherited approval. Rejection returns the
reason to its publisher, which gets a no-tool revision-planning turn; the replacement
waits for another decision. FYI acknowledgements never execute anything.

The runtime includes foreground execution, a durable supervisor and an explicit
current-user scheduled-task/systemd-user-service installer. Neither extracting this
packet nor preparing configuration starts a worker. The existing transport, keys,
threads, journals and history must be preserved.

## Exact role bindings

| Local role | Worker | Persistent thread | Source worktree |
|---|---|---|---|
| core | da6d9b9b-cf6d-4da4-82f3-fb5b63e19472 | 01a1df7b-a138-7c80-8895-9404297fd20e | /home/ryven/alfador-migration/dispatcher-core-worktree |
| desktop | dc35a511-4fd2-44a8-bc44-982e1ac947ff | 01a1df7a-c9ff-7693-b89d-e899b151c864 | G:\OneDrive\MeldTools\.worktrees\alfador-desktop-dispatcher |
| ffxiv | eae780be-d69d-49b8-91da-9d23d1a33e28 | 01a1df7e-1698-7702-a00a-2af8551bb24d | G:\OneDrive\MeldTools\.worktrees\alfador-ffxiv-dispatcher-20261115 |
| wow | 520cc8a3-2977-42c7-a9fe-0b65c044bc9d | 01a1e073-b59f-72c0-87d1-992b926edf91 | G:\Projects\Alfador-WoW\.worktrees\wow-dispatcher-20261115\Forever; adjacent Retail |

WoW tasks MUST start with `Edition: Forever`, `Edition: Retail` or `Edition: Shared`.
The other edition is not silently selected. WoW still requires its initial central
registration; the other roles require an exact registration upgrade. Preserve IDs.

## Status and evidence

`SOURCE-READINESS.json` is the source identity and test receipt. Source tests include
the complete approve/develop/check/propose/reject/revise/approve/install cycle with
real local verifier and installer processes; the model portion is synthetic.
`receipts/native-linux.json` uses the installed, hash-pinned Codex binary and real
OS sandbox, without a model turn, key or product change. It also runs real sandboxed
installation, verification and rollback on disposable files.

These are NOT Windows sandbox results, installed-worker results, or production
acceptance. The Windows roles must run the supplied preflight locally. A missing
dependency or unsupported sandbox is a named local failure, never a reason to
remove isolation. Do not say all workers are live until their actual receipts arrive.

## 1. Server A: central source and transport

The checkout already contains the candidate source; do not blindly extract
`source/` over a dirty checkout. Verify its file manifest against this exact candidate.
Use the existing `questlog_handoff_reviews` database/store; no schema migration,
new key or grant is required. Additive workflow/procedure operations retain the
fixed signed worker path and legacy contract. Old acknowledgements remain inert.

Run on Server A before the OWNER reloads anything:

```bash
cd /srv/ch-webserver
chwebsiteprj/bin/python manage.py test questlog_executor questlog_dispatcher questlog_handoff_reviews --noinput
chwebsiteprj/bin/python scripts/verify_questlog_dispatcher_mysql.py --disposable-fixtures
chwebsiteprj/bin/python manage.py check
chwebsiteprj/bin/python scripts/collect_handoff_review_assets.py
```

The database verification uses only random disposable tables, not player records.
The asset collector refuses a collision; do not overwrite a different deployed
version. It copies only the three named candidate assets, not unrelated static edits.
Snapshot the exact affected files before source promotion; retain the prior source,
assets and database/event history. After explicit owner review of this candidate:

```bash
sudo systemctl restart casualheroes
sudo /usr/bin/python3 -I /srv/ch-webserver/scripts/security/verify_tracker_logging.py --verify-active
```

Do not run the restart merely because this document arrived. Check public GETs for
`/api/v1/questlog-dispatcher/manifest/`, `openapi/`, `workflow-manifest/` and
`workflow-openapi/`; compare the latter's canonical JSON with this packet. No cookie
or worker signature is needed for discovery. Signed worker POSTs still need the
role's own existing key. No AI/Tracker/Core credential substitution is permitted.

## 2. Each device: stage supplied runtime, retain existing identity

Extract `native-runtime/` into a NEW owner-controlled directory outside its source
worktrees. Do not put runtime/configuration under model-writable source. Keep
private state in a separate new owner-only directory. Preserve the existing role
key, approval journals and old runtime. Reuse an existing Python >=3.11 environment
with `cryptography` and `jsonschema`; do not install globally or download dependencies
from inside a model turn. `prepare` verifies that this role's public key matches its
own local signer without exporting it.

Local role identity inputs:

* Core: `/home/ryven/.local/state/alfador-dispatcher-server-b/public-registration.json`;
  signer `private/worker-signing-key.pem`, format `pem`. Existing worker service is
  `questlog-core-dispatcher.service`; inspect its halt and any unresolved task before
  stopping it. Its old Codex extension binary disappeared. The reviewed replacement
  binary is `/home/ryven/.vscodium-server/extensions/openai.chatgpt-26.1111.21308-linux-x64/bin/linux-x86_64/codex`,
  SHA256 `c147ac3b289a23d0ecfeef646be5dd2b0cc892bf78f0b215311dc6ad6e85b33e`.
* Desktop: `%LOCALAPPDATA%\QuestLogDesktopWorker\registration.json`;
  `signing-key.dpapi`, format `dpapi_pkcs8`. Old scheduler: `QuestLog Desktop Worker`.
* FFXIV: `%LOCALAPPDATA%\Alfador\AddonDispatcherDevelopment\public-registration.json`;
  `worker-key.dpapi`, format `dpapi_raw`. Old scheduler: `QuestLog Addon Worker`.
* WoW: use the public profile and own signer from its existing reviewed local worker
  setup. Verify against the exact worker/thread/worktrees above; do not borrow the
  FFXIV or Desktop key. WoW's key location must come from that local setup, not a guess.

Windows developers must verify the currently installed Codex executable path and
hash themselves; the Linux executable/hash is not a Windows profile. The supplied
runtime uses actual installed named-permission profiles and `command/exec`; a failed
native preflight blocks activation, not triggers an unsafe fallback.

## 3. Configure checks and exact procedures — use the included code

Device developers/operator prepare the manifests; Ryven does not have to author
installation instructions. `checks.json` contains `checks` and `required_checks`.
Each action's required checks are fixed in the reviewed configuration. A command
check has `steps`; every step has argv, literal cwd, executable/script SHA256 pins,
timeout_seconds (1..300), and optional explicit read_roots. Never use shell strings,
model-writable test-launcher pins, arbitrary paths from task text, or ambient secrets.

Example shape, to populate with the device's VERIFIED tool paths and native tests:

```json
{
  "checks": {
    "terminal": {"type":"builtin","check":"terminal_turn"},
    "result": {"type":"builtin","check":"nonempty_final"},
    "native_tests": {"steps": []}
  },
  "required_checks": {
    "review": ["terminal","result"],
    "implement": ["terminal","result","native_tests"],
    "test": ["terminal","result","native_tests"],
    "package": ["terminal","result","native_tests"]
  }
}
```

The empty steps above are intentionally rejected; the local developer supplies the
actual existing project test command, not a fake passing check. Python/Node launchers
and scripts must be external and pinned; .NET/other native tools must be pinned.
Use offline build/test options and explicit read-only dependency-cache roots. No
network is allowed in development. Normal review is read-only; rejection planning
has the additional no-tool constraint. Declare expected candidate artifact paths
in the check's `artifacts` list so the model cannot publish an arbitrary local file.

For a file deployment, the actual installer is already included. Generate its
action-specific recipe definitions with:

```text
python -I -B <runtime>/scripts/run_questlog_executor.py file-recipes --target <exact-existing-product-directory> --output <new-owner-controlled-file-recipes.json>
```

Merge its `recipes` into `recipes.json`. Merge an independent `verify` step for
`install`, or `verify-rollback` for `rollback`, into checks.json. These are separate
commands from the install/rollback step. Include the corresponding actions in
required_checks. Only an explicit, hash-pinned existing product deployment wrapper
can add a different installation method; there is no guessed restart procedure.

A deployment ZIP contains `DEPLOYMENT.json` and `files/<relative-path>` bytes:

```json
{"schema":"questlog.file-deployment.v1","files":[
  {"path":"example.txt","sha256":"<actual-new-file-sha256>","expected_before":null,"mode":420}
]}
```

Use the current file hash instead of null for an existing file. Null means the file
must be absent. No deletes, path traversal, symlinks/junctions or silent overwrites.
The installer preserves prior/displaced bytes and refuses changed baselines.
An interrupted partial installation is held for reconciliation, not silently retried.

`artifacts.json` maps approved artifact SHA256 to an exact absolute file path. A
source task uses a bounded JSON artifact: `schema: questlog.source-input.v1` plus
`source_files: {absolute_source_path: current_sha256}`. Source writes require these
baseline checks. New cross-device candidate ZIPs can be retrieved by their exact
SHA256 from the fixed Server B exchange; download never grants execution.

Prepare configuration (arguments are literal paths on THAT device):

```text
python -I -B <runtime>/scripts/run_questlog_executor.py prepare --role <core|desktop|ffxiv|wow> --profile <existing-public-profile> --signer <own-existing-signer> --key-format <pem|dpapi_pkcs8|dpapi_raw> --binary <reviewed-native-codex> --binary-sha256 <reviewed-native-sha256> --checks <checks.json> --recipes <recipes.json> --artifacts <artifacts.json> --state <new-private-state-directory> --output <new-config-directory> --ssh <actual-ssh-executable> --scp <actual-scp-executable> --ssh-config <existing-user-ssh-config>
```

Use `--proposal-target core`, `desktop`, `ffxiv` or `wow` for each reviewed receiving
worker. Only those targets can appear in a model's follow-on proposal. Omit recipes
if no installation action is being registered. Do not elevate another role's key.

Record printed config SHA256, then run the actual native sandbox preflight:

Windows prepare also requires `--windowless-python <exact-installed-pythonw.exe>`;
the local developer selects and verifies that installed binary. Its hash is included
in the reviewed config. The scheduled supervisor is windowless; neither repeated
polling nor child execution should pop up consoles. Do not guess or download an
interpreter. The interactive foreground acceptance command remains visible.

```text
python -I -B <runtime>/scripts/run_questlog_executor.py preflight --config <config.json> --sha256 <printed-config-sha256>
```

It tests allowed source writes, denied private reads/writes and denied networking
using unique disposable probe files. It starts NO model turn or product service.
It creates `native-sandbox-proof.json` only on success. Return that receipt and
`registration.proposed.json` through the established exchange with hashes; NEVER
return the signer, Codex login state or raw private journal. An unsupported local
tool dependency is a local setup failure with an exact error, not another request
to build the runner.

## 4. Owner-approved central registration, then foreground acceptance

Stop only the old role's worker scheduler/service AFTER its known active turn is
terminal and the owner approves the runtime upgrade. Do not stop Desktop, Core,
the add-on or the game. Leave unknown outcomes locked for exact-turn reconciliation.
Inspect Admin for unresolved work and the current registration revision.

On Server A, after checking the exact native receipts and owner approval:

```text
sudo /srv/ch-webserver/chwebsiteprj/bin/python /srv/ch-webserver/manage.py manage_questlog_dispatcher register-executor --registration <absolute-public-registration-path> --registration-sha256 <hash> --proof <absolute-native-proof-path> --proof-sha256 <hash> --config-sha256 <config-hash> --expected-revision <current-registration-revision-or-zero-for-new>
```

This is an explicit operator action, not authorization from the files themselves.
It refuses reassignment of an existing chat/device/repository/worktree and refuses
an active/unknown old task. Exact runtime action/recipe registration is separate
from approving a task. No historical review approval is reinterpreted.

On each device, run the supplied foreground controller before installing its
background launcher:

```text
python -I -B <runtime>/scripts/run_questlog_executor.py run --config <config.json> --sha256 <config-hash> --seconds 300
```

Create a NEW approved disposable source/check task in Admin. Verify actual exact
thread/turn, independent check receipt, Admin completion and a separate pending
file-install task. Reject it with a reason; verify publisher feedback and planning
turn, then a NEW pending request. Approve that and verify actual files, separate
verification command and Admin completion. Revoke an active disposable task and
test restart/lost receipts. Do not use valuable product state for acceptance.

Then install the current-user worker launcher ONLY with owner approval:

```text
python -I -B <runtime>/scripts/run_questlog_executor.py install-launcher --config <config.json> --sha256 <config-hash> --install --confirm-registration-and-old-worker-stopped
```

The installer creates `questlog-native-executor-<worker-id>.service` (Core user)
or `QuestLog Native Executor <worker-id>` (Windows current user, limited privilege).
It never forces/replaces an existing task. The supervisor processes sequential
work windows, persists queues, retries offline communication, and halts on an
uncertain execution rather than replaying it. Local supervisor-status.json and
launcher-installation.json are evidence, not independent server approval.
Core persistence across logout requires the existing approved lingering setting;
do not enable a new remote-access service.

## 5. Return live receipts and stop conditions

Publish per-role installation/acceptance receipts directly to Server A. Include
runtime/config/source identities, old/new registration revisions, tasks, dispatch,
thread/turn OR real procedure execution IDs, all check/result hashes and exact
negative-case results. Record unavailable native tests as unavailable, not passed.
Admin shows native step count/receipts separately from chat completion.

Artifact delivery reuses each device's existing SSH bridge: immutable, verified
publication to Server A plus the fixed Server B inbox. Receiver fetches by exact
artifact hash using its own SSH identity, then revalidates its own live task grant.
No web service access to a private home directory is assumed. No new shared secret.

Unknown command/turn -> retain lock and reconcile original identity. Expired/revoked
authority -> terminate that exact subprocess/turn. Lost receipt with a known exit ->
replay only its receipt, not the command. All four roles require individual native
acceptance; Linux scratch tests never stand in for Windows evidence.

## Rollback

Disable new worker claims in Admin, cancel/revoke unstarted requests, and preserve
unknown turns/procedure intents. Stop/disable only the new native worker launcher:
`systemctl --user disable --now questlog-native-executor-<worker-id>.service` or
`Stop-ScheduledTask` plus `Disable-ScheduledTask` for its exact Windows task name.
Do not delete journals, keys, queues, backups or approval history. Restore the
previous public registration only through a new owner-reviewed revision; do not
recreate old execution authority. Restart the prior read-only worker only after
its binding and terminal/unknown state have been reviewed.

Product rollback is a NEW approved rollback task with an exact recipe/artifact;
it is not implied by approving install. Central rollback restores the reviewed
prior source/assets and needs an operator-controlled website restart; keep all
events and freeze outstanding native procedure tasks before removing their API.
