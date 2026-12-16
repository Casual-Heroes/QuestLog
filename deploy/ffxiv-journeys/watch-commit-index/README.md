# Journey Watchlist history

Each missing selected counter previously triggered its own receipt scan.
Batch the lookups, preserve the existing JSON commit predicate and add
an optional index to exclude unrelated receipts before JSON extraction.

Rehearse on Server A with the QuestLog Python environment.

    bash deploy/bin/questlog-stage -- bash deploy/ffxiv-journeys/watch-commit-index/rehearse.sh

Use the same MariaDB version and SQL mode as production. Confirm the
reviewed expression reflects exactly, the existing Moments index remains
present, the new names are free, and backup, disk and metadata lock
budgets are adequate. Review the plan, write impact and query latency
before release. Require CI, owner gates and the four-game preflight.

Install the compatible application first and drain all old workers before
applying add.sql. Verify Tracker readiness with no marker, after the
virtual column and after the index. Use a bounded metadata lock wait and
stop on any error. Never fall back to a blocking rebuild. Check direct
Tracker uploads, saved progress, protected reads and browser response
times. Verify job swap, zone load, reconnect, explicit Pause and Resume
with the owner and obtain all four fresh Core receipt pairs.

For rollback keep compatible code running while applying rollback.sql.
If only the column exists, run only the second statement after checking
its definition. Verify the previous schema, then restore the previous
matching code and Tracker pin. Never load old workers with the marker
present. The ordinary receipt data and Moments index remain intact.
