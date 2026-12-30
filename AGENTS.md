# QuestLog Repository Agent Instructions

## Security First Building
## Scope and authority

- These rules apply to every change, including generated code, tests, dependencies, infrastructure, configuration, and migrations. Repo-specific rules may add stricter requirements, not weaken this baseline.
- Before editing, read the repo instructions and follow existing patterns and tooling. Identify affected trust boundaries: identity, permissions, sensitive data, external calls, and production impact.
- Keep diffs focused. Ask the owner before changing authentication, permissions, sensitive-data handling, public exposure, or destructive migrations. Never push, merge, publish, deploy, or change production without the owner's explicit approval for that action.
- Never bypass a failing check, weaken a test, suppress a security finding, or disable a control just to ship.

## Required security controls

- Review applicable OWASP Top 10 risks. For web and API changes, use relevant OWASP ASVS requirements as verification criteria. Use NIST CSF 2.0 and ISO/IEC 27001:2022 for governance and risk management. Do not claim compliance from a code review or passing scan.
- Enforce authentication and authorization server-side. Deny by default. Check permissions and resource ownership on every protected action. Scope user, service, and agent identities to the minimum access needed. Never trust client-provided roles, ownership, or tenant IDs.
- Validate input at trust boundaries. Use parameterized SQL or the ORM's safe query APIs, context-appropriate output escaping, and framework CSRF protection for cookie-authenticated writes. Restrict server-side outbound destinations. Apply rate and size limits to public or resource-intensive endpoints.
- Keep secrets out of code, logs, fixtures, URLs, and client bundles. Use approved secret storage and separate credentials per environment. Require HTTPS with certificate validation. Use supported encryption at rest for sensitive stored data and vetted password hashing if the app stores passwords. Never use real user data in tests.
- Audit authentication, permission changes, admin actions, and sensitive writes. Record actor, action, target, timestamp, and outcome. Never log credentials, tokens, or sensitive payloads.
- For AI features, treat prompts, retrieved content, and model output as untrusted. Enforce identity, permissions, tool allowlists, argument validation, and usage limits outside the model. Require human approval for consequential actions. Keep private context isolated by user and tenant.

## Coding standards

- Python: follow repo linting and formatting; type public interfaces, handle expected errors explicitly, and test edge cases.
- SQL: parameterize values; constrain queries to the authorized scope; use transactions where writes must succeed together; document migration and recovery steps. Do not use direct SQL in application code.
- HTML/CSS/JS: use semantic, accessible markup and existing design conventions. Avoid unsafe HTML insertion. Keep secrets and authorization decisions off the client.
- All languages: favor clear, maintainable code. Use approved dependencies, lock versions where supported, and update docs when behavior or configuration changes.

## Definition of done and production gate

- Run applicable format, lint, type, build, and test checks, plus the repo's static security, dependency, and secret scans. For changed security controls, add tests for allowed and denied behavior. Where relevant, cover cross-user or cross-tenant access and sensitive-data exposure.
- Before production, required CI checks and reviews must pass for the exact revision being released. Do not release with unresolved critical or high findings affecting the change, failing required checks, missing verification, or missing owner approval.
- For schema, infrastructure, or access-control changes, document staging validation and rollback or recovery before requesting release approval.
- Report what changed, what you ran, what passed, what you could not verify, and what still blocks release. If you couldn't run a required check, say so. Do not mark the change production-ready.

## Owner approval for behavior changes

- Get the owner's explicit approval for the exact change before implementing,
  staging, or activating any change to an established setting, default, fallback,
  or client-facing behavior. A bug report, performance request, or approval to
  deploy a different fix does not grant that approval.
- For Alfador on QuestLog and Core, spoken replies use MP3. Keep the approved
  streaming, buffering, and failure behavior. Changing the codec, audio format,
  delivery mode, or fallback requires explicit approval, including changes
  implemented in code rather than configuration. Never introduce a WAV reply
  path or fallback without an explicit decision superseding the MP3 requirement.
- Before asking for approval, record the current and proposed behavior, affected
  clients and services, reason, and verification steps in
  [DECISION-DOCUMENTS.md](DECISION-DOCUMENTS.md). While approval is pending,
  diagnose the issue and test fixes that preserve the approved behavior.

## Regression checks for Alfador releases

- Build from the current verified release and preserve its existing fixes.
  Check the candidate diff for unintended reversions before packaging.
- Add the reported failure to the release regression suite and rerun the
  existing checks for the affected paths. For item replies, cover earlier
  page-open phrases, explicit-only navigation, MP3 delivery, and acquisition
  wording. Run the checks on source and the extracted release archive.
- Pin the full manifest of the current verified release, including file hashes
  and modes. Declare the exact paths each update may add, remove, or change.
  Compare the extracted candidate with that baseline and fail packaging on
  any change outside those paths. Carry earlier regression checks forward.

## FFXIV Tracker continuity gate

- Run `bash deploy/bin/check-ffxiv-tracker-continuity` before packaging
  QuestLog or Alfador updates. The checked-in pin catches changes to the
  protected Tracker lease, receipt, settings, and Journey presentation files.
  Do not regenerate it to clear a regression. An intentional change needs
  exact owner review and replacement evidence for the pinned paths.
- On Server A, run the same check with `--server-a` through
  `deploy/bin/questlog-stage --` to check the served assets and the Journey
  and Tracker suites. A successful Server A check cannot validate an added
  or changed Mythic or Core build. Keep their exact release receipts and
  verify the same Journey through a job swap, zone load, reconnect, and
  explicit Pause before closing a continuity incident.

## Required public research deployment gate

The checker and reviewed registry are required release inputs. If either is
unavailable in the release environment, stop before cutover.

- Run the four-game public research gate for every Server A QuestLog deployment,
  including unrelated site changes. Before switching traffic, run
  `deploy/bin/check-alfador-lookup-continuity.py --registry <reviewed-registry> --pre-cutover-root <extracted-release>`
  through `deploy/bin/questlog-stage --` using the QuestLog virtual environment.
  Check the exact candidate tree against the reviewed release documents.
  A missing or invalid pin or a failed check blocks cutover.
- After activation, run fresh search-to-record checks through the running Core
  for Elden Ring, Reforged, Convergence and FFXIV. Pass their protected
  search and record call references to the same checker with
  `--registry <reviewed-registry> --core-receipts <references> --after <activation-epoch>`.
  This checks the installed registry, the guarded workers, and the live Core
  receipts. Complete the deployment only when all four pass.
- If either check fails, retain the last known-good release or restore its
  code, data, and matching registry and pin files together. Recheck before
  returning traffic. A pin-only rollback paired with newer code is invalid.

## Temporary staging on Server A

- Run temporary builds, test runs, and archive extraction through
  `bash deploy/bin/questlog-stage -- <command>`. Use the directory in
  `$TMPDIR` for explicit working paths. The wrapper requires the
  `/mnt/gamestoreage2` mount and removes its scratch directory when the command
  finishes.
- Copy deliverables out of scratch before the command exits. Preserve active
  releases, registered Git worktrees, and durable review evidence. Do not stage
  against root-backed `/tmp` or `/var/tmp`.

## Game release cutovers

- Treat each game update as one release across the website, desktop data
  downloads, Tracker, and research. Inventory calculations, equipment and
  acquisition, shops, maps and media, bosses, and existing save bindings.
- Verify current-version responses and download hashes, then repeat the checks
  against the live site after activation. Keep inherited material's provenance
  explicit. If a changed source row cannot be joined to its public record, list
  the gap and keep the release pending full acceptance.

## Secret handling

- Never add live passwords, tokens, webhook URLs, session values, private keys,
  database connection strings, or other credentials to source, migrations,
  templates, tests, documentation, fixtures, examples, logs, or commit messages.
- Read credentials only from the repository's approved environment/configuration
  boundary. Keep `.env.example` values empty.
- Before every commit, inspect the staged diff and run
  `python3 scripts/security/check_staged_secrets.py`.
- Do not bypass, broadly allowlist, or weaken secret scanning to make a commit
  pass. Review false positives narrowly and document any fingerprint-specific
  exception.
- If a secret is exposed, stop displaying or using it, revoke or rotate it, and
  treat Git-history cleanup as a separate coordinated operation.

## Git safety

- Preserve unrelated user changes and keep them out of task commits.
- Do not rewrite history, force-push, delete refs, or resolve a secret alert as a
  false positive without explicit owner approval.
- Passing tests, creating a commit, pushing a branch, merging, restarting, and
  deploying are separate states. Report each accurately.

## Steps to always provide.

- Always provide next steps and the next device that needs to get the work
- Always provide the command to run so the user knows what to do next
- Alwawys provide a summary of why we are changing or updating the so the user has a summary of code changes and the work inovled.

## Bug review on every update

- Record every confirmed bug in [docs/pinnged-bugs.md](docs/pinnged-bugs.md),
  with its original failure, status, and pinned regression or acceptance
  evidence. For every bug fix, pin a regression check that fails when the
  bug returns. When the owner approves the Git changes,
  commit and push the fix and its regression check together.
- On every update, review existing bug fixes against the exact release
  candidate and rerun their pinned checks. Carry the checks forward across
  rebases, packaging, and deployment.
- Read the full pinned bug registry at the start of each update. Account for
  every entry in the release evidence with its check result, open status, or
  the owning device and evidence still needed. A passing aggregate test suite
  cannot stand in for a missing check on the exact artifact or another device.
  Compare the registry against GitHub main before release so local entries
  and fixes already on main both carry forward.
- Block release when a pinned check fails or a fixed bug returns. Restore the
  fix and rerun the checks. Do not drop, weaken, or replace a pin to make a
  candidate pass.

## Game data ownership

For every supported game, QuestLog is the source of truth for saved player data. Add-ons and trackers send observations directly to the QuestLog API. Desktop and Gaming Workspace read saved game state from that API. They must not relay tracker uploads, overwrite QuestLog from a local cache, or promote a local record to authoritative state. If QuestLog is unavailable, label cached data as last synced or show that data is unavailable.

Before changing game sync, read the shared Game Data Sync runbook. A game-specific exception or change of owner requires my explicit approval. I run the live acceptance test; automated checks do not replace it.
