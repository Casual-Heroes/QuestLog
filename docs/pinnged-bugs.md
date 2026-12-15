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
