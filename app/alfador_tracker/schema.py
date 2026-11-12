"""Additive tables only: legacy listener, QuestLink and game rows are untouched."""
from sqlalchemy import (MetaData, Table, Column, String, Integer, BigInteger,
                        Boolean, Text, UniqueConstraint, Index)

metadata = MetaData()

clients = Table('web_alfador_tracker_clients', metadata,
    Column('client_id', String(40), primary_key=True),
    Column('enabled', Boolean, nullable=False, default=False),
    Column('allowed_owners', Text, nullable=False),
    Column('scopes', String(256), nullable=False),
    Column('minimum_version', String(32), nullable=False),
    Column('policy_version', Integer, nullable=False, default=1),
    Column('updated_at', BigInteger, nullable=False))

authorizations = Table('web_alfador_tracker_authorizations', metadata,
    Column('id', String(64), primary_key=True),
    Column('owner_id', BigInteger, nullable=False, default=0),
    Column('client_id', String(40), nullable=False),
    Column('browser_hash', String(64), nullable=False),
    Column('state_hash', String(64), nullable=False),
    Column('state_encrypted', Text, nullable=False),
    Column('pkce_challenge', String(43), nullable=False),
    Column('redirect_uri', String(200), nullable=False),
    Column('scopes', String(256), nullable=False),
    Column('status', String(20), nullable=False),
    Column('app_version', String(32), nullable=False),
    Column('created_at', BigInteger, nullable=False),
    Column('expires_at', BigInteger, nullable=False),
    Column('code_hash', String(64), unique=True),
    Column('code_expires_at', BigInteger),
    Column('consumed_at', BigInteger),
    Index('ix_at_authorization_expiry', 'expires_at'))

grants = Table('web_alfador_tracker_grants', metadata,
    Column('id', String(64), primary_key=True),
    Column('owner_id', BigInteger, nullable=False),
    Column('client_id', String(40), nullable=False),
    Column('audience', String(64), nullable=False),
    Column('installation_id', String(80), nullable=False),
    Column('device_name', String(80), nullable=False),
    Column('scopes', String(256), nullable=False),
    Column('created_at', BigInteger, nullable=False),
    Column('idle_expires_at', BigInteger, nullable=False),
    Column('absolute_expires_at', BigInteger, nullable=False),
    Column('revoked_at', BigInteger),
    Column('revocation_reason', String(40)),
    Index('ix_at_grant_owner', 'owner_id', 'client_id', 'installation_id'),
    Index('ix_at_grant_expiry', 'absolute_expires_at'))

credentials = Table('web_alfador_tracker_credentials', metadata,
    Column('digest', String(64), primary_key=True),
    Column('grant_id', String(64), nullable=False),
    Column('kind', String(12), nullable=False),
    Column('created_at', BigInteger, nullable=False),
    Column('expires_at', BigInteger, nullable=False),
    Column('consumed_at', BigInteger),
    Index('ix_at_credential_grant', 'grant_id'),
    Index('ix_at_credential_expiry', 'expires_at'))

subjects = Table('web_alfador_tracker_subjects', metadata,
    Column('id', String(64), primary_key=True),
    Column('owner_id', BigInteger, nullable=False, unique=True))

resources = Table('web_alfador_tracker_resources', metadata,
    Column('id', String(64), primary_key=True),
    Column('owner_id', BigInteger, nullable=False),
    Column('kind', String(16), nullable=False),
    Column('game', String(24), nullable=False),
    Column('source_id', BigInteger, nullable=False),
    UniqueConstraint('owner_id', 'kind', 'game', 'source_id', name='uq_at_resource_source'))

rates = Table('web_alfador_tracker_rate_buckets', metadata,
    Column('key', String(64), primary_key=True),
    Column('window', BigInteger, primary_key=True),
    Column('count', Integer, nullable=False),
    Column('expires_at', BigInteger, nullable=False),
    Index('ix_at_rate_expiry', 'expires_at'))

audits = Table('web_alfador_tracker_audit', metadata,
    Column('id', String(64), primary_key=True),
    Column('owner_id', BigInteger),
    Column('grant_id', String(64)),
    Column('event', String(40), nullable=False),
    Column('decision', String(16), nullable=False),
    Column('reason', String(64), nullable=False),
    Column('request_id', String(64), nullable=False),
    Column('created_at', BigInteger, nullable=False),
    Column('policy_version', Integer, nullable=False),
    Column('app_version', String(32)),
    Column('protocol_version', Integer),
    Column('duration_ms', Integer, nullable=False, default=0),
    Column('response_bytes', Integer, nullable=False, default=0),
    Index('ix_at_audit_expiry', 'created_at'))
