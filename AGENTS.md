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
- SQL: parameterize values; constrain queries to the authorized scope; use transactions where writes must succeed together; document migration and recovery steps.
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
