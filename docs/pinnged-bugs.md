# QuestLog pinned bugs and regressions

Keep the observed failure, fix status, exact regression check and release
evidence for every confirmed bug. Open issues stay open until their
owning device and acceptance evidence are verified. Carry these checks
forward on every update under [AGENTS.md](../AGENTS.md).

| Bug or regression | Status and pin |
| --- | --- |
| ERR 2.3.11.3 historical goods remained in current website listings | Corrected in the isolated candidate. Keep [historical routing acceptance](../scripts/check_err_23113_historical_routing.py). All 123 old exact URLs must resolve while current goods listings, wiki search, and research exclude retired IDs. Check that ordinary Elden Ring remains unaffected and unknown detail URLs still return 404. Production cutover and live verification remain pending. |
| Tracker review returns Refresh required repeatedly in Chromium | ER and ERR enrollment and ERR recovery forms preserve the same-origin browser POST. The secure-form regressions in `app.alfador_tracker.test_enrollment` and `app.alfador_tracker.test_recovery` require valid origin and token, explicit approval, and separate Desktop consumption. |
| FFXIV browser snapshots can fail while scanning retained Recent Moments receipts | The indexed candidate retains the latest 30 eligible moments. Run the [MariaDB regression](../deploy/ffxiv-journeys/moments-index/rehearse.sh) with 100,000 routine receipts, all six event kinds, sparse history, order, Journey isolation, new writes, authorized reads before and after the migration, and rollback. Live acceptance is pending. |
| FFXIV QuestLog rejects the next valid context update after an unrelated Journey revision | The staged fix accepts the exact next context from the same active generation. The [Tracker regression](../questlog_ffxiv_journeys/tests.py) covers revision drift, receipt reconciliation, replay, expiry and Pause. Live verification is pending. |
| FFXIV browser waits for a second request despite verified gear in the main snapshot | The staged fix renders verified slots immediately and labels briefly retained gear Last synced. The [browser regression](../questlog_ffxiv_journeys/test_workspace_refresh.cjs) withholds the second response and checks expiry, recovery and access loss. Live verification is pending. |
| FFXIV Journey snapshot outlives its tracking lease during repeated Watchlist history reads | Open for activation and Mythic acceptance. The [multi-goal regression](../questlog_ffxiv_journeys/test_watchlist_retention.py) must resolve all selected counters in one history pass and preserve membership boundaries. Run the [MariaDB rehearsal](../deploy/ffxiv-journeys/watch-commit-index/rehearse.sh) with the Moments index installed. |
| Adding the Watchlist index marker makes the previous Tracker schema validator reject the receipt table | Reproduced before activation. The [schema rehearsal](../deploy/ffxiv-journeys/watch-commit-index/rehearse.py) requires readiness at each forward and reverse step and rejection of an ordinary column or an unexpected expression. Activate compatible workers before adding the marker and remove it before reverting workers. |
