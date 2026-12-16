ALTER TABLE web_ffxiv_journey_receipts
    ADD COLUMN watch_commit BOOLEAN AS (
        COALESCE(BINARY JSON_VALUE(payload, '$.action') = 'commit', 0)
    ) VIRTUAL, ALGORITHM=INPLACE, LOCK=NONE;

ALTER TABLE web_ffxiv_journey_receipts
    ADD INDEX ix_ffj_watch_commit (journey_id, watch_commit),
    ALGORITHM=INPLACE, LOCK=NONE;
