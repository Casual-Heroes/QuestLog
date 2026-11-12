"""Separate explicit-install research gate; never install or enable on request."""
from sqlalchemy import MetaData, Table, Column, String, BigInteger, Boolean, Text

metadata = MetaData()
policy = Table('web_alfador_ai_research_policy', metadata,
    Column('id', String(20), primary_key=True),
    Column('enabled', Boolean, nullable=False),
    Column('owner_ids', Text, nullable=False),
    Column('core_release', String(120), nullable=False),
    Column('desktop_version', String(40), nullable=False),
    Column('broker_verified', Boolean, nullable=False),
    Column('transport_verified', Boolean, nullable=False),
    Column('updated_at', BigInteger, nullable=False),
    mysql_engine='InnoDB', mysql_charset='utf8mb4', mysql_collate='utf8mb4_bin')
