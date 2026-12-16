ALTER TABLE web_ffxiv_journey_receipts DROP INDEX ix_ffj_watch_commit, ALGORITHM=INPLACE, LOCK=NONE;
ALTER TABLE web_ffxiv_journey_receipts DROP COLUMN watch_commit, ALGORITHM=INPLACE, LOCK=NONE;
