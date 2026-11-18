"""Explicit-install world-reference ledger, separate from existing research sessions."""
from sqlalchemy import MetaData,Table,Column,String,Text,BigInteger,Boolean,Index,UniqueConstraint,inspect
from sqlalchemy.dialects.mysql import MEDIUMTEXT

metadata=MetaData()
OPTIONS=dict(mysql_engine='InnoDB',mysql_charset='utf8mb4',mysql_collate='utf8mb4_bin')
policy=Table('web_ffxiv_world_policy',metadata,Column('id',String(20),primary_key=True),
    Column('enabled',Boolean,nullable=False),Column('owner_ids',Text,nullable=False),
    Column('release_json',Text,nullable=False),Column('updated_at',BigInteger,nullable=False),**OPTIONS)
sessions=Table('web_ffxiv_world_sessions',metadata,Column('id',String(64),primary_key=True),
    Column('owner_id',BigInteger,nullable=False),Column('grant_id',String(64),nullable=False),
    Column('subject_id',String(64),nullable=False),Column('device_id',String(128),nullable=False),
    Column('release_digest',String(64),nullable=False),Column('request_key',String(36),nullable=False),
    Column('status',String(16),nullable=False),Column('created_at',BigInteger,nullable=False),
    Column('last_activity_at',BigInteger,nullable=False),Column('absolute_expires_at',BigInteger,nullable=False),
    Column('calls',BigInteger,nullable=False),Column('response_bytes',BigInteger,nullable=False),
    Column('inflight_key',String(36)),Column('inflight_until',BigInteger),
    UniqueConstraint('grant_id','request_key',name='uq_ffworld_start'),
    Index('ix_ffworld_session_retention','created_at'),**OPTIONS)
calls=Table('web_ffxiv_world_calls',metadata,Column('session_id',String(64),primary_key=True),
    Column('request_key',String(36),primary_key=True),Column('request_digest',String(64),nullable=False),
    Column('status',String(16),nullable=False),Column('reply_json',Text().with_variant(MEDIUMTEXT(),'mysql').with_variant(MEDIUMTEXT(),'mariadb')),
    Column('created_at',BigInteger,nullable=False),**OPTIONS)


def ready(db):
    inspector=inspect(db.connection())
    for table in metadata.sorted_tables:
        if not inspector.has_table(table.name) or {v['name'] for v in inspector.get_columns(table.name)}!=set(table.c.keys()):return False
        if inspector.get_pk_constraint(table.name).get('constrained_columns')!=list(table.primary_key.columns.keys()):return False
        required={tuple(c.columns.keys()) for c in table.constraints if isinstance(c,UniqueConstraint)}
        if not required<={tuple(c['column_names']) for c in inspector.get_unique_constraints(table.name)}:return False
        indexes={tuple(index['column_names']) for index in inspector.get_indexes(table.name)}
        if any(tuple(column.name for column in index.columns) not in indexes for index in table.indexes):return False
        if db.bind.dialect.name in ('mysql','mariadb'):
            options=inspector.get_table_options(table.name)
            if str(options.get('mysql_engine',options.get('mariadb_engine',''))).lower()!='innodb':return False
            if options.get('mysql_collate',options.get('mariadb_collate'))!='utf8mb4_bin':return False
    return True
