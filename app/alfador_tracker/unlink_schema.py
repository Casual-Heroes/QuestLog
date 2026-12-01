"""Durable unlink evidence; no deletion of Journey or historical records."""
from sqlalchemy import MetaData, Table, Column, String, BigInteger, Text, UniqueConstraint

metadata = MetaData()
events = Table('web_at_binding_unlinks', metadata,
    Column('id', String(64), primary_key=True), Column('owner_id', BigInteger, nullable=False),
    Column('source_id', BigInteger, nullable=False), Column('binding_id', String(64), nullable=False),
    Column('previous_revision', String(64), nullable=False), Column('unlinked_revision', String(64), nullable=False),
    Column('binding_json', Text, nullable=False), Column('state_json', Text),
    Column('operation_key', String(36), nullable=False), Column('created_at', BigInteger, nullable=False),
    UniqueConstraint('owner_id', 'operation_key', name='uq_at_unlink_operation'),
    mysql_engine='InnoDB', mysql_charset='utf8mb4', mysql_collate='utf8mb4_bin')
