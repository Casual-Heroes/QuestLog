"""Read numeric observations within the active, uninterrupted membership."""
from itertools import groupby

from sqlalchemy import JSON, Boolean, and_, case, cast, column, func, inspect, select, true, type_coerce
from sqlalchemy.dialects.mysql import CHAR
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
    # Keep the exact JSON check on both schema versions. The optional MariaDB
    # index excludes routine Tracker receipts before parsing their payloads.
    filters = [receipts.c.journey_id == journey, payload['action'].as_string() == 'commit',
               commit_snapshot.is_not(None)]
    if db.get_bind().dialect.name in ('mysql', 'mariadb'):
        inspector = inspect(db.connection())
        indexed = any(index['name'] == 'ix_ffj_watch_commit'
                      and index['column_names'] == ['journey_id', 'watch_commit']
                      for index in inspector.get_indexes(receipts.name))
        if indexed and any(info['name'] == 'watch_commit' and schema.watch_commit_marker(info)
                           for info in inspector.get_columns(receipts.name)):
            filters.append(column('watch_commit', Boolean) == true())

        # Match the snapshot primary key's width and binary collation. Otherwise
        # MariaDB scans the derived JSON keys for each block of snapshots.
        # Never truncate an oversized receipt ID into an existing snapshot.
        width = snapshots.c.id.type.length
        bounded = case((func.char_length(commit_snapshot) <= width, commit_snapshot))
        commit_snapshot = cast(bounded, CHAR(width, charset="utf8mb4")).collate("utf8mb4_bin")
    commits = (select(commit_snapshot.label('snapshot_id'),
                      func.min(payload['expected_revision'].as_integer() + 1).label('revision'))
               .where(*filters)
               .group_by(commit_snapshot).having(func.count() == 1).subquery())
    history = (select(snapshots.c.id.label('snapshot_id'), snapshots.c.observed_at,
                      snapshots.c.generation, commits.c.revision)
               .select_from(snapshots.outerjoin(commits, commits.c.snapshot_id == snapshots.c.id))
               .where(snapshots.c.journey_id == journey, snapshots.c.status == 'committed',
                      snapshots.c.complete.is_(True))).subquery()
    query = (select(history, records.c.achievement_id, records.c.current, records.c.target, records.c.completed)
             .select_from(history.outerjoin(records, and_(records.c.snapshot_id == history.c.snapshot_id,
                                                         records.c.achievement_id.in_(ids))))
             .order_by(history.c.revision.desc(), history.c.snapshot_id))

    # Use one database read so all rows share the same committed history.
    # Walk it backwards. The first absence ends that achievement's membership.
    pending = set(ids)
    saved = {}
    active_revision = None
    prior_revision = None
    for snapshot, group in groupby(db.execute(query).mappings(), key=lambda row: row['snapshot_id']):
        observations = list(group)
        revision = observations[0]['revision']
        # A missing or ambiguous revision cannot prove uninterrupted membership.
        if revision is None or revision == prior_revision:
            return {}
        prior_revision = revision
        if snapshot == active_snapshot:
            active_revision = revision
        elif active_revision is not None and revision < active_revision and pending:
            current = {item['achievement_id']: item for item in observations}
            pending.intersection_update(current)
            for identity in tuple(pending):
                observation = current[identity]
                if numeric(observation):
                    saved[identity] = dict(observation)
                    pending.remove(identity)
    return saved


def display_rows(db: Session, journey: str, snapshot: str, rows: list) -> list[dict]:
    saved = retained_progress(db, journey, snapshot, rows)
    return [
        {**row, **{field: saved[row['achievement_id']][field] for field in PROGRESS_FIELDS}}
        if row['achievement_id'] in saved else dict(row)
        for row in rows
    ]
