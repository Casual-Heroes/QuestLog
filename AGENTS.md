# QuestLog Repository Agent Instructions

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
