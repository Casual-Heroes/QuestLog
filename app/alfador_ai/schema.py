"""Additive AI-only persistence. Installation is an explicit operator action."""
from sqlalchemy import MetaData, Table, Column, String, BigInteger, Boolean, Text, Index

metadata = MetaData()
steam_budgets = Table('web_steam_activity_budgets', metadata,
    Column('key', String(64), primary_key=True),
    Column('events', Text, nullable=False),
    Column('failure_until', BigInteger, nullable=False, default=0),
    Column('failure_reason', String(40), nullable=False, default=''),
    Column('updated_at', BigInteger, nullable=False))
activity_policy = Table('web_alfador_ai_activity_policy', metadata,
    Column('id', String(20), primary_key=True),
    Column('enabled', Boolean, nullable=False),
    Column('core_release', String(120), nullable=False),
    Column('desktop_version', String(40), nullable=False),
    Column('updated_at', BigInteger, nullable=False))
steam_links = Table('web_steam_activity_links', metadata,
    Column('owner_id', BigInteger, primary_key=True),
    Column('identity_digest', String(64), nullable=False),
    Column('generation', String(64), nullable=False))
clients = Table('web_alfador_ai_clients', metadata,
    Column('id', String(40), primary_key=True),
    Column('enabled', Boolean, nullable=False),
    Column('owners', Text, nullable=False),
    Column('updated_at', BigInteger, nullable=False))
authorizations = Table('web_alfador_ai_authorizations', metadata,
    Column('id', String(64), primary_key=True),
    Column('owner_id', BigInteger, nullable=False),
    Column('browser_hash', String(64)),
    Column('device_id', String(128), nullable=False),
    Column('redirect_uri', String(200), nullable=False),
    Column('state_encrypted', Text, nullable=False),
    Column('challenge', String(43), nullable=False),
    Column('scopes', String(64), nullable=False),
    Column('status', String(16), nullable=False),
    Column('created_at', BigInteger, nullable=False),
    Column('expires_at', BigInteger, nullable=False),
    Column('code_hash', String(64), unique=True),
    Column('code_expires_at', BigInteger),
    Index('ix_ai_auth_expiry', 'expires_at'))
subjects = Table('web_alfador_ai_subjects', metadata,
    Column('id', String(64), primary_key=True),
    Column('owner_id', BigInteger, nullable=False, unique=True))
grants = Table('web_alfador_ai_grants', metadata,
    Column('id', String(64), primary_key=True),
    Column('owner_id', BigInteger, nullable=False),
    Column('device_id', String(128), nullable=False),
    Column('scopes', String(64), nullable=False),
    Column('consent_version', String(40), nullable=False),
    Column('created_at', BigInteger, nullable=False),
    Column('absolute_expires_at', BigInteger, nullable=False),
    Column('idle_expires_at', BigInteger, nullable=False),
    Column('revoked_at', BigInteger),
    Index('ix_ai_grant_owner', 'owner_id'))
credentials = Table('web_alfador_ai_credentials', metadata,
    Column('digest', String(64), primary_key=True),
    Column('grant_id', String(64), nullable=False),
    Column('kind', String(12), nullable=False),
    Column('issued_at', BigInteger, nullable=False),
    Column('expires_at', BigInteger, nullable=False),
    Column('consumed_at', BigInteger),
    Index('ix_ai_credential_grant', 'grant_id'))
rates = Table('web_alfador_ai_rates', metadata,
    Column('key', String(64), primary_key=True),
    Column('window', BigInteger, primary_key=True),
    Column('count', BigInteger, nullable=False))
audits = Table('web_alfador_ai_audit', metadata,
    Column('id', String(64), primary_key=True),
    Column('owner_id', BigInteger),
    Column('grant_id', String(64)),
    Column('event', String(40), nullable=False),
    Column('decision', String(12), nullable=False),
    Column('request_id', String(64), nullable=False),
    Column('created_at', BigInteger, nullable=False))
