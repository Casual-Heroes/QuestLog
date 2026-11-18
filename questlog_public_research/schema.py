"""Explicit additive InnoDB idempotency ledger; not private-resource authority."""
from sqlalchemy import MetaData,Table,Column,String,BigInteger,Index,inspect

metadata=MetaData()
starts=Table('web_ai_research_public_starts',metadata,
    Column('owner_id',BigInteger,nullable=False),Column('grant_id',String(64),primary_key=True),
    Column('request_key',String(36),primary_key=True),Column('request_digest',String(64),nullable=False),
    Column('session_id',String(64),nullable=False),Column('created_at',BigInteger,nullable=False),
    Index('ix_ai_public_start_retention','created_at'),
    mysql_engine='InnoDB',mysql_charset='utf8mb4',mysql_collate='utf8mb4_bin')


def ready(db):
    inspector=inspect(db.connection())
    if not inspector.has_table(starts.name):return False
    if {c['name'] for c in inspector.get_columns(starts.name)}!=set(starts.c.keys()):return False
    if inspector.get_pk_constraint(starts.name).get('constrained_columns')!=['grant_id','request_key']:return False
    if ('created_at',) not in {tuple(index['column_names']) for index in inspector.get_indexes(starts.name)}:return False
    if db.bind.dialect.name in ('mysql','mariadb'):
        options=inspector.get_table_options(starts.name)
        if str(options.get('mysql_engine',options.get('mariadb_engine',''))).lower()!='innodb':return False
        if str(options.get('mysql_collate',options.get('mariadb_collate',''))).lower()!='utf8mb4_bin':return False
    return True
