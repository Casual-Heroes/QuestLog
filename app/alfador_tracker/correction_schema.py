"""Additive, explicitly installed binding-correction policy and evidence ledger."""
from sqlalchemy import MetaData, Table, Column, String, BigInteger, Boolean, Text, UniqueConstraint

metadata = MetaData()
OPTIONS = dict(mysql_engine='InnoDB', mysql_charset='utf8mb4', mysql_collate='utf8mb4_bin')
policy = Table('web_at_correction_policy', metadata,
    Column('id', String(20), primary_key=True), Column('enabled', Boolean, nullable=False),
    Column('owner_ids', Text, nullable=False), Column('mysql_verified_at', BigInteger),
    Column('verified_digest', String(64)), **OPTIONS)
requests = Table('web_at_correction_requests', metadata,
    Column('id', String(64), primary_key=True), Column('owner_id', BigInteger, nullable=False),
    Column('grant_id', String(64), nullable=False), Column('journey_id', String(64), nullable=False),
    Column('binding_id', String(64), nullable=False), Column('binding_revision', String(64), nullable=False),
    Column('journey_revision', String(64), nullable=False), Column('old_binding_json', Text, nullable=False),
    Column('new_claim_json', Text), Column('evidence_digest', String(64)),
    Column('challenge', String(64), nullable=False), Column('operation_key', String(36), nullable=False),
    Column('request_digest', String(64), nullable=False), Column('status', String(20), nullable=False),
    Column('created_at', BigInteger, nullable=False), Column('expires_at', BigInteger, nullable=False),
    Column('approved_at', BigInteger), Column('consumed_at', BigInteger),
    Column('consume_key', String(36)), Column('consume_digest', String(64)), Column('receipt_json', Text),
    UniqueConstraint('grant_id', 'operation_key', name='uq_at_correction_request_key'),
    UniqueConstraint('grant_id', 'consume_key', name='uq_at_correction_consume_key'), **OPTIONS)
