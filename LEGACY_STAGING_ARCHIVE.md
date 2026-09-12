# Legacy staging snapshot

This branch preserves the complete local staging worktree captured on
September 12, 2026. It is an archive for recovery and comparison. It is not a
deployment branch and must not be merged directly into production.

The snapshot contains absolute symbolic links that originally connected this
worktree to files under `/srv/ch-webserver`. Those links do not contain the
linked files and will not work in a normal clone. Review and replace them with
versioned assets before using any archived code in another branch.

No environment files, private keys, certificate bundles, or recognized
provider token formats were detected before the snapshot was committed.
Synthetic credentials and credentialed URLs in tests and documentation are
examples used to verify redaction and request-security behavior.
