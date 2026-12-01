"""Durable text transcript for the private QuestLog web body."""

import sqlite3
from contextlib import closing


PAGE_SIZE = 20


class WebHistory:
    def __init__(self, path, owner):
        self.path = path
        self.owner = owner

    def connect(self):
        return closing(sqlite3.connect(self.path, timeout=1))

    def initialize(self):
        with self.connect() as db, db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS web_messages (
                    id INTEGER PRIMARY KEY,
                    owner TEXT NOT NULL,
                    role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
                    text TEXT NOT NULL
                )
            """)
            db.execute("CREATE INDEX IF NOT EXISTS web_messages_owner ON web_messages(owner, id)")

    def append(self, role, text):
        with self.connect() as db, db:
            row = db.execute(
                "INSERT INTO web_messages (owner, role, text) VALUES (?, ?, ?)",
                (self.owner, role, text),
            )
            return row.lastrowid

    def page(self, before):
        with self.connect() as db:
            rows = db.execute(
                "SELECT id, role, text FROM web_messages WHERE owner = ? AND id < ? "
                "ORDER BY id DESC LIMIT ?",
                (self.owner, before, PAGE_SIZE + 1),
            ).fetchall()
        messages = [dict(id=key, role=role, text=text) for key, role, text in reversed(rows[:PAGE_SIZE])]
        return messages, messages[0]["id"] if len(rows) > PAGE_SIZE else None
