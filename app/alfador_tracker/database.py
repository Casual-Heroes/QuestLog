"""Bounded independent pool; still shares the production database capacity."""
from contextlib import contextmanager
from functools import lru_cache
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session
from app.db import get_database_url


@lru_cache(maxsize=1)
def engine():
    value = create_engine(get_database_url(), pool_size=5, max_overflow=5,
        pool_timeout=2, pool_pre_ping=True, pool_recycle=900,
        isolation_level='READ COMMITTED', hide_parameters=True,
        connect_args={'connect_timeout': 3, 'read_timeout': 3, 'write_timeout': 3})
    @event.listens_for(value, 'connect')
    def limits(connection, _record):
        cursor = connection.cursor()
        try:
            cursor.execute('SET SESSION innodb_lock_wait_timeout=2')
        finally:
            cursor.close()
    return value


@contextmanager
def session():
    with Session(engine(), expire_on_commit=False) as db:
        try:
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
