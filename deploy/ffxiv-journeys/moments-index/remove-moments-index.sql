ALTER TABLE web_ffxiv_journey_receipts
    DROP INDEX ix_ffj_recent_moment,
    DROP COLUMN recent_moment;
