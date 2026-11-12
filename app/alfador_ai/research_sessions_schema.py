"""Explicit-install, InnoDB-only research sessions, release pins and admission ledger."""
from sqlalchemy import MetaData, Table, Column, String, BigInteger, Text, UniqueConstraint
from sqlalchemy.dialects.mysql import MEDIUMTEXT

metadata = MetaData()
OPTIONS = dict(mysql_engine='InnoDB', mysql_charset='utf8mb4', mysql_collate='utf8mb4_bin')
DOCUMENT = Text().with_variant(MEDIUMTEXT(), 'mysql').with_variant(MEDIUMTEXT(), 'mariadb')
releases = Table('web_ai_research_releases', metadata,
    Column('game', String(40), primary_key=True), Column('document_json', Text, nullable=False), **OPTIONS)
slots = Table('web_ai_research_owner_slots', metadata,
    Column('owner_id', BigInteger, primary_key=True), Column('session_id', String(64), nullable=False), **OPTIONS)
sessions = Table('web_ai_research_sessions', metadata,
    Column('id', String(64), primary_key=True), Column('owner_id', BigInteger, nullable=False),
    Column('grant_id', String(64), nullable=False), Column('device_id', String(128), nullable=False),
    Column('subject_id', String(64), nullable=False), Column('game', String(40), nullable=False),
    Column('mode', String(20), nullable=False), Column('release_json', Text, nullable=False),
    Column('resources_json', Text, nullable=False), Column('status', String(20), nullable=False),
    Column('request_key', String(36), nullable=False), Column('request_digest', String(64), nullable=False),
    Column('created_at', BigInteger, nullable=False), Column('approved_at', BigInteger),
    Column('last_activity_at', BigInteger, nullable=False), Column('absolute_expires_at', BigInteger, nullable=False),
    Column('call_count', BigInteger, nullable=False), Column('response_bytes', BigInteger, nullable=False),
    Column('inflight_key', String(36)), Column('inflight_until', BigInteger),
    UniqueConstraint('grant_id', 'request_key', name='uq_ai_research_session_request'), **OPTIONS)
calls = Table('web_ai_research_calls', metadata,
    Column('session_id', String(64), primary_key=True), Column('key', String(36), primary_key=True),
    Column('request_digest', String(64), nullable=False), Column('status', String(20), nullable=False),
    Column('created_at', BigInteger, nullable=False), Column('completed_at', BigInteger),
    Column('reply_json', DOCUMENT), Column('error_code', String(64)),
    Column('duration_ms', BigInteger), Column('response_bytes', BigInteger), **OPTIONS)
workers = Table('web_ai_research_workers', metadata,
    Column('id', BigInteger, primary_key=True), Column('session_id', String(64)),
    Column('call_key', String(36)), Column('expires_at', BigInteger, nullable=False), **OPTIONS)
security_events = Table('web_ai_research_security_events', metadata,
    Column('id', String(64), primary_key=True), Column('owner_id', BigInteger),
    Column('grant_id', String(64)), Column('session_id', String(64)),
    Column('reason', String(64), nullable=False), Column('request_id', String(64), nullable=False),
    Column('created_at', BigInteger, nullable=False), **OPTIONS)
