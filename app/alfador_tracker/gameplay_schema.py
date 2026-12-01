"""Explicitly installed native gameplay ledger; never automatic DDL on reads."""
from sqlalchemy import MetaData, Table, Column, String, BigInteger, Boolean, Text, UniqueConstraint, Index
from sqlalchemy.dialects.mysql import MEDIUMTEXT

metadata = MetaData()
OPTIONS = dict(mysql_engine='InnoDB', mysql_charset='utf8mb4', mysql_collate='utf8mb4_bin')
DOCUMENT = Text().with_variant(MEDIUMTEXT(), 'mysql').with_variant(MEDIUMTEXT(), 'mariadb')
policy = Table('web_at_gameplay_policy', metadata,
    Column('id', String(20), primary_key=True), Column('enabled', Boolean, nullable=False),
    Column('stream_verified_at', BigInteger), Column('mysql_verified_at', BigInteger),
    Column('verified_digest', String(64)), **OPTIONS)
state = Table('web_at_gameplay_state', metadata,
    Column('binding_id', String(64), primary_key=True), Column('owner_id', BigInteger, nullable=False),
    Column('journey_id', String(64), nullable=False), Column('source_id', BigInteger, nullable=False),
    Column('version', BigInteger, nullable=False), Column('mode', String(20), nullable=False),
    Column('game_running', Boolean, nullable=False), Column('epoch', String(64), nullable=False),
    Column('last_seen_ms', BigInteger, nullable=False), Column('accounted_ms', BigInteger, nullable=False),
    Column('sitting_epoch_ms', BigInteger, nullable=False), Column('life_epoch_ms', BigInteger, nullable=False),
    Column('session_ms', BigInteger, nullable=False), Column('life_ms', BigInteger, nullable=False),
    Column('lifetime_ms', BigInteger, nullable=False), Column('longest_ms', BigInteger, nullable=False),
    Column('session_deaths', BigInteger, nullable=False), Column('last_death_ms', BigInteger, nullable=False),
    Column('pulse_sequence', BigInteger, nullable=False), Column('pulse_digest', String(64)),
    Column('pulse_reply', DOCUMENT), Column('last_changes', DOCUMENT, nullable=False),
    Column('fury_base', BigInteger, nullable=False), Column('hollow_base', BigInteger, nullable=False),
    UniqueConstraint('owner_id','source_id',name='uq_at_gameplay_journey'), **OPTIONS)
events = Table('web_at_gameplay_events', metadata,
    Column('id', String(36), primary_key=True), Column('owner_id', BigInteger, primary_key=True),
    Column('binding_id', String(64), primary_key=True), Column('journey_id', String(64), nullable=False),
    Column('kind', String(20), nullable=False), Column('request_digest', String(64), nullable=False),
    Column('payload_json', Text, nullable=False), Column('received_ms', BigInteger, nullable=False),
    Column('version', BigInteger, nullable=False), Column('reversed_by', String(36)),
    Column('ordinal', BigInteger, nullable=False),
    Index('ix_at_gameplay_event_binding','owner_id','binding_id','version'), **OPTIONS)
operations = Table('web_at_gameplay_operations', metadata,
    Column('id', String(36), primary_key=True), Column('owner_id', BigInteger, primary_key=True),
    Column('grant_id', String(64), primary_key=True), Column('binding_id', String(64), nullable=False),
    Column('journey_id', String(64), nullable=False), Column('request_digest', String(64), nullable=False),
    Column('reply_json', DOCUMENT, nullable=False), Column('created_ms', BigInteger, nullable=False),
    Index('ix_at_gameplay_operation_owner','owner_id','created_ms'), **OPTIONS)
