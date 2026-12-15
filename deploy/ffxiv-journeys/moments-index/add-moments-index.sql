ALTER TABLE web_ffxiv_journey_receipts
    ADD COLUMN recent_moment BOOLEAN AS (
        COALESCE(BINARY JSON_VALUE(payload, '$.event.kind') IN
            ('player_died', 'alive_again', 'duty_wiped', 'duty_started', 'duty_completed', 'duty_recommenced'), 0)
    ) VIRTUAL, ALGORITHM=INPLACE, LOCK=NONE;

ALTER TABLE web_ffxiv_journey_receipts
    ADD INDEX ix_ffj_recent_moment (journey_id, recent_moment, created_at, operation_id),
    ALGORITHM=INPLACE, LOCK=NONE;
