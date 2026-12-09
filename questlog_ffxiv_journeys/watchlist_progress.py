"""Read numeric observations within the active, uninterrupted membership."""
from sqlalchemy import JSON, func, select, type_coerce
from sqlalchemy.orm import Session

from . import schema

PROGRESS_FIELDS = ('current', 'target', 'completed')


def numeric(row) -> bool:
    return (row['current'] is not None and row['target'] is not None
            and 0 <= row['current'] <= row['target'] and row['target'] > 0)


def retained_progress(db: Session, journey: str, active_snapshot: str, rows: list) -> dict:
    ids = [row['achievement_id'] for row in rows if not numeric(row)]
    if not ids:
        return {}

    snapshots, records, receipts = schema.snapshots, schema.watch, schema.receipts
    payload = type_coerce(receipts.c.payload, JSON)
    commit_snapshot = payload['snapshot_id'].as_string()
    commits = (select(commit_snapshot.label('snapshot_id'),
                      func.min(payload['expected_revision'].as_integer() + 1).label('revision'))
               .where(receipts.c.journey_id == journey, payload['action'].as_string() == 'commit',
                      commit_snapshot.is_not(None))
               .group_by(commit_snapshot).having(func.count() == 1).subquery())
    history = (select(snapshots.c.id, snapshots.c.observed_at, snapshots.c.generation, commits.c.revision)
               .select_from(snapshots.outerjoin(commits, commits.c.snapshot_id == snapshots.c.id))
               .where(snapshots.c.journey_id == journey, snapshots.c.status == 'committed',
                      snapshots.c.complete.is_(True)).cte('watch_history'))
    active_revision = select(history.c.revision).where(history.c.id == active_snapshot).correlate(None).scalar_subquery()
    # If the receipt history has a gap, the server cannot prove uninterrupted
    # membership for a carried value. The active row itself remains readable.
    missing_receipt = select(history.c.id).where(history.c.revision.is_(None)).correlate(None).exists()
    later = history.alias('later_watch_history')
    membership = records.alias('later_watch_membership')
    later_removal = (select(later.c.id)
                     .select_from(later.outerjoin(membership, (membership.c.snapshot_id == later.c.id)
                                                  & (membership.c.achievement_id == records.c.achievement_id)))
                     .where(later.c.revision > history.c.revision, later.c.revision <= active_revision,
                            membership.c.achievement_id.is_(None))
                     .correlate(history, records).exists())
    observed = (select(records.c.achievement_id, records.c.current, records.c.target, records.c.completed,
                       history.c.observed_at, history.c.generation,
                       func.row_number().over(
                           partition_by=records.c.achievement_id, order_by=history.c.revision.desc()
                       ).label('observation_rank'))
                .select_from(records.join(history, history.c.id == records.c.snapshot_id))
                .where(records.c.achievement_id.in_(ids), records.c.current >= 0,
                       records.c.target > 0, records.c.current <= records.c.target,
                       history.c.revision < active_revision,
                       ~missing_receipt, ~later_removal).subquery())
    result = db.execute(select(observed).where(observed.c.observation_rank == 1)).mappings()
    return {row['achievement_id']: row for row in result}


def display_rows(db: Session, journey: str, snapshot: str, rows: list) -> list[dict]:
    saved = retained_progress(db, journey, snapshot, rows)
    return [
        {**row, **{field: saved[row['achievement_id']][field] for field in PROGRESS_FIELDS}}
        if row['achievement_id'] in saved else dict(row)
        for row in rows
    ]
