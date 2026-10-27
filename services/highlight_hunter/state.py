from __future__ import annotations

import sqlite3
import threading
import time
from pathlib import Path


DDL = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS settings (
  key TEXT PRIMARY KEY, value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
  id TEXT PRIMARY KEY, title TEXT NOT NULL, status TEXT NOT NULL,
  started_at_ms INTEGER NOT NULL, ended_at_ms INTEGER,
  remote_synced INTEGER NOT NULL DEFAULT 0, created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_one_active_session
  ON sessions(status) WHERE status='active';
CREATE TABLE IF NOT EXISTS signals (
  id TEXT PRIMARY KEY, session_id TEXT NOT NULL REFERENCES sessions(id),
  source TEXT NOT NULL, kind TEXT NOT NULL, occurred_at_ms INTEGER NOT NULL,
  strength REAL NOT NULL, text_value TEXT, payload_json TEXT NOT NULL,
  created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS candidates (
  id TEXT PRIMARY KEY, session_id TEXT NOT NULL REFERENCES sessions(id),
  signal_id TEXT NOT NULL REFERENCES signals(id), dedupe_key TEXT NOT NULL,
  title TEXT NOT NULL, score REAL NOT NULL, explanation TEXT NOT NULL,
  source_kind TEXT NOT NULL, state TEXT NOT NULL,
  capture_requested_at INTEGER, captured_at_ms INTEGER,
  local_path TEXT, duration_seconds INTEGER, size_bytes INTEGER,
  sha256 TEXT, decision_actor TEXT, decided_at INTEGER,
  remote_state TEXT, remote_public_id TEXT, created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL,
  UNIQUE(session_id,dedupe_key)
);
CREATE INDEX IF NOT EXISTS idx_candidates_work ON candidates(state,updated_at);
CREATE TABLE IF NOT EXISTS file_observations (
  path TEXT PRIMARY KEY, size_bytes INTEGER NOT NULL, mtime_ns INTEGER NOT NULL,
  first_stable_at INTEGER, matched_candidate_id TEXT, updated_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS uploads (
  candidate_id TEXT PRIMARY KEY REFERENCES candidates(id),
  state TEXT NOT NULL, drive_file_id TEXT, folder_id TEXT, session_uri TEXT,
  uploaded_bytes INTEGER NOT NULL DEFAULT 0, total_bytes INTEGER,
  drive_size INTEGER, drive_checksum TEXT, attempts INTEGER NOT NULL DEFAULT 0,
  last_error TEXT, next_attempt_at INTEGER, trashed_at INTEGER, deleted_at INTEGER,
  updated_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS deliveries (
  idempotency_key TEXT PRIMARY KEY, candidate_id TEXT NOT NULL,
  channel TEXT NOT NULL, state TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
  last_error TEXT, delivered_at INTEGER, updated_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS retention_audit (
  id INTEGER PRIMARY KEY AUTOINCREMENT, candidate_id TEXT,
  action TEXT NOT NULL, outcome TEXT NOT NULL, reason TEXT,
  evidence_json TEXT NOT NULL, created_at INTEGER NOT NULL
);
"""


class State:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.db = sqlite3.connect(
            self.path, timeout=30, isolation_level=None, check_same_thread=False,
        )
        self.db.row_factory = sqlite3.Row
        self.db.executescript(DDL)
        try:
            self.path.chmod(0o600)
        except OSError:
            pass

    def transaction(self):
        return _Transaction(self.db, self._lock)

    def one(self, sql, values=()):
        with self._lock:
            return self.db.execute(sql, values).fetchone()

    def all(self, sql, values=()):
        with self._lock:
            return self.db.execute(sql, values).fetchall()

    def execute(self, sql, values=()):
        with self._lock:
            return self.db.execute(sql, values)

    def setting(self, key, default=None):
        row = self.one("SELECT value FROM settings WHERE key=?", (key,))
        return row["value"] if row else default

    def set_setting(self, key, value):
        self.execute(
            "INSERT INTO settings(key,value) VALUES (?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (str(key), str(value)),
        )

    def close(self):
        with self._lock:
            self.db.close()


class _Transaction:
    def __init__(self, db, lock):
        self.db = db
        self.lock = lock

    def __enter__(self):
        self.lock.acquire()
        self.db.execute("BEGIN IMMEDIATE")
        return self.db

    def __exit__(self, exc_type, exc, tb):
        try:
            self.db.execute("ROLLBACK" if exc_type else "COMMIT")
        finally:
            self.lock.release()
        return False


def now():
    return int(time.time())
