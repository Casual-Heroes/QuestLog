"""Explicit additive installation only; never auto-creates production tables."""
from sqlalchemy import MetaData, Table, Column, String, Text, BigInteger, Boolean, Index, UniqueConstraint, inspect

metadata = MetaData()
OPTIONS = dict(mysql_engine='InnoDB', mysql_charset='utf8mb4', mysql_collate='utf8mb4_bin')
policy = Table('web_ffxiv_journey_policy', metadata,
    Column('id', String(16), primary_key=True), Column('enabled', Boolean, nullable=False),
    Column('owner_ids', Text, nullable=False), **OPTIONS)
links = Table('web_ffxiv_journey_links', metadata,
    Column('id', String(64), primary_key=True), Column('owner_id', BigInteger, nullable=False),
    Column('grant_id', String(64), nullable=False), Column('claim', Text, nullable=False),
    Column('status', String(16), nullable=False), Column('created_at', BigInteger, nullable=False),
    Column('expires_at', BigInteger, nullable=False), Column('journey_id', String(64)), **OPTIONS)
journeys = Table('web_ffxiv_journeys', metadata,
    Column('id', String(64), primary_key=True), Column('owner_id', BigInteger, nullable=False),
    Column('name', String(100), nullable=False), Column('character_commitment', String(64)),
    Column('source_id', BigInteger, unique=True),
    Column('canonical_baseline', Text, nullable=False, default='{}'),
    Column('character_label', String(80), nullable=False), Column('grant_id', String(64)),
    Column('revision', BigInteger, nullable=False), Column('state', Text, nullable=False),
    Column('active_snapshot', String(64)), Column('selected', Text, nullable=False),
    Column('created_at', BigInteger, nullable=False),
    UniqueConstraint('owner_id', 'character_commitment', name='uq_ffj_owner_character'), **OPTIONS)
receipts = Table('web_ffxiv_journey_receipts', metadata,
    Column('journey_id', String(64), primary_key=True), Column('operation_id', String(80), primary_key=True),
    Column('digest', String(64), nullable=False), Column('created_at', BigInteger, nullable=False),
    Column('payload', Text, nullable=False),
    Index('ix_ffj_receipt_time', 'created_at'), **OPTIONS)
snapshots = Table('web_ffxiv_watch_snapshots', metadata,
    Column('id', String(64), primary_key=True), Column('journey_id', String(64), nullable=False),
    Column('generation', String(32), nullable=False), Column('observed_at', BigInteger, nullable=False),
    Column('expires_at', BigInteger, nullable=False), Column('next_chunk', BigInteger, nullable=False),
    Column('status', String(16), nullable=False), Column('row_count', BigInteger, nullable=False),
    Column('complete', Boolean, nullable=False), **OPTIONS)
watch = Table('web_ffxiv_watch_rows', metadata,
    Column('snapshot_id', String(64), primary_key=True), Column('achievement_id', BigInteger, primary_key=True),
    Column('current', BigInteger), Column('target', BigInteger), Column('completed', Boolean), **OPTIONS)
catalog = Table('web_ffxiv_goal_catalog', metadata,
    Column('achievement_id', BigInteger, primary_key=True), Column('name', String(200), nullable=False),
    Column('reward', Text), Column('release', String(80), nullable=False),
    Column('source_digest', String(64), nullable=False), **OPTIONS)
generations = Table('web_ffxiv_journey_generations', metadata,
    Column('journey_id', String(64), primary_key=True), Column('generation', String(32), primary_key=True),
    Column('created_at', BigInteger, nullable=False), **OPTIONS)


def watch_commit_marker(info: dict) -> bool:
    """Match the reviewed MariaDB virtual expression, including case-sensitive JSON values."""
    computed = info.get('computed') or {}
    return (computed.get('persisted') is False
            and computed.get('sqltext') == (
                "(coalesce(cast(json_value(`payload`,'$.action') as char charset binary) = 'commit',0))"
            ))


def ready(db):
    inspector = inspect(db.connection())
    for table in metadata.sorted_tables:
        if not inspector.has_table(table.name):
            return False
        columns = {col['name']: col for col in inspector.get_columns(table.name)}
        if table is receipts and columns.get('recent_moment', {}).get('computed'):
            del columns['recent_moment']
        if table is receipts and watch_commit_marker(columns.get('watch_commit', {})):
            del columns['watch_commit']
        if set(columns) != set(table.c.keys()):
            return False
        if inspector.get_pk_constraint(table.name).get('constrained_columns') != [c.name for c in table.primary_key]:
            return False
        if db.bind.dialect.name in ('mysql', 'mariadb'):
            options = inspector.get_table_options(table.name)
            if str(options.get('mysql_engine', options.get('mariadb_engine', ''))).lower() != 'innodb':
                return False
            if str(options.get('mysql_collate', options.get('mariadb_collate', ''))).lower() != 'utf8mb4_bin':
                return False
    return True
