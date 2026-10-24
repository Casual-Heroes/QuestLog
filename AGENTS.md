# QuestLog Repository Agent Instructions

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
