"""Explicitly installed enrollment metadata, separate from legacy game tables.

Not included in the existing automatic Tracker installer. An operator must back
up and install these tables deliberately before registration can be enabled.
"""
from sqlalchemy import MetaData, Table, Column, String, BigInteger, Integer, Text, UniqueConstraint, Index

metadata = MetaData()
requests = Table('web_at_enrollment_requests', metadata,
    Column('id', String(64), primary_key=True), Column('owner_id', BigInteger, nullable=False),
    Column('grant_id', String(64), nullable=False), Column('journey_id', String(64), nullable=False),
    Column('source_id', BigInteger, nullable=False), Column('game', String(24), nullable=False),
    Column('release_json', Text, nullable=False), Column('claim_json', Text, nullable=False),
    Column('journey_revision', String(64), nullable=False), Column('request_digest', String(64), nullable=False),
    Column('operation_key', String(36), nullable=False), Column('status', String(20), nullable=False),
    Column('created_at', BigInteger, nullable=False), Column('expires_at', BigInteger, nullable=False),
    Column('approved_at', BigInteger), Column('consumed_at', BigInteger),
    Column('consume_key', String(36)), Column('consume_digest', String(64)),
    Column('binding_id', String(64)),
    UniqueConstraint('grant_id', 'operation_key', name='uq_at_enroll_request_key'),
    UniqueConstraint('grant_id', 'consume_key', name='uq_at_enroll_consume_key'),
    Index('ix_at_enroll_owner', 'owner_id', 'created_at'),
    mysql_engine='InnoDB', mysql_charset='utf8mb4', mysql_collate='utf8mb4_bin')

bindings = Table('web_at_enrollments', metadata,
    Column('id', String(64), primary_key=True), Column('owner_id', BigInteger, nullable=False),
    Column('grant_id', String(64), nullable=False), Column('journey_id', String(64), nullable=False),
    Column('source_id', BigInteger, nullable=False), Column('game', String(24), nullable=False),
    Column('release_json', Text, nullable=False), Column('claim_json', Text, nullable=False),
    Column('request_id', String(64), nullable=False), Column('created_at', BigInteger, nullable=False),
    Column('revision', String(64), nullable=False),
    Column('save_digest', String(64), nullable=False), Column('character_digest', String(32), nullable=False),
    Column('save_slot', Integer, nullable=False),
    UniqueConstraint('owner_id', 'source_id', name='uq_at_enroll_journey'),
    UniqueConstraint('owner_id', 'game', 'save_digest', 'save_slot', name='uq_at_enroll_local_identity'),
    mysql_engine='InnoDB', mysql_charset='utf8mb4', mysql_collate='utf8mb4_bin')
