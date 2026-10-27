from __future__ import annotations

import json
import secrets
import time

from .adapters import capture_adapter
from .files import discover_completed_files
from .scoring import score_signal
from .state import now


def new_id(prefix):
    return f"{prefix}_{secrets.token_urlsafe(12).replace('-', '').replace('_', '')[:16]}"


class Engine:
    def __init__(self, state, config, questlog=None):
        self.state = state
        self.config = config
        self.questlog = questlog
        self.capture = capture_adapter(config)

    def start_session(self, title, session_id=None, started_at_ms=None):
        session_id = session_id or new_id("sess")
        timestamp = int(started_at_ms or time.time() * 1000)
        with self.state.transaction() as db:
            if db.execute("SELECT 1 FROM sessions WHERE status='active'").fetchone():
                raise ValueError("Complete the active session before starting another.")
            current = now()
            db.execute(
                "INSERT INTO sessions(id,title,status,started_at_ms,created_at,updated_at) "
                "VALUES (?,?, 'active', ?,?,?)",
                (session_id, str(title).strip()[:200] or "Livestream highlights", timestamp, current, current),
            )
        self.sync_sessions()
        return session_id

    def complete_session(self, ended_at_ms=None):
        row = self.state.one("SELECT * FROM sessions WHERE status='active'")
        if not row:
            raise ValueError("There is no active session.")
        ended = int(ended_at_ms or time.time() * 1000)
        if ended < row["started_at_ms"]:
            raise ValueError("Session end cannot be before its start.")
        self.state.execute(
            "UPDATE sessions SET status='completed',ended_at_ms=?,remote_synced=0,updated_at=? WHERE id=?",
            (ended, now(), row["id"]),
        )
        self.sync_sessions()

    def ingest_signal(self, signal):
        session = self.state.one("SELECT * FROM sessions WHERE status='active'")
        if not session:
            raise ValueError("Start a session before sending highlight signals.")
        signal_id = str(signal.get("id") or new_id("sig"))
        source = str(signal.get("source") or "manual")[:32]
        kind = str(signal.get("kind") or "game_event")[:32].lower()
        occurred = int(signal.get("occurred_at_ms") or time.time() * 1000)
        strength = max(0.0, min(1.0, float(signal.get("strength", 0.5))))
        text_value = str(signal.get("text") or "")[:1000]
        dedupe_key = str(signal.get("dedupe_key") or f"{kind}:{occurred // 10000}")[:160]
        existing = self.state.one("SELECT id FROM candidates WHERE session_id=? AND dedupe_key=?",
                                  (session["id"], dedupe_key))
        if existing:
            return existing["id"], False
        last = self.state.one(
            "SELECT capture_requested_at FROM candidates WHERE session_id=? "
            "AND capture_requested_at IS NOT NULL ORDER BY capture_requested_at DESC LIMIT 1",
            (session["id"],),
        )
        current = now()
        score, explanation = score_signal(
            self.state,
            {"kind": kind, "strength": strength, "text": text_value},
            getattr(self.config, "source_scores", {}),
            getattr(self.config, "keyword_scores", {}),
        )
        candidate_id = new_id("clip")
        state = "candidate"
        if score >= self.config.score_threshold and (
            not last or current - int(last["capture_requested_at"]) >= self.config.cooldown_seconds
        ):
            state = "capture_requested"
        title = str(signal.get("title") or text_value or kind.replace("_", " ").title())[:200]
        with self.state.transaction() as db:
            db.execute(
                "INSERT INTO signals(id,session_id,source,kind,occurred_at_ms,strength,text_value,payload_json,created_at) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (signal_id, session["id"], source, kind, occurred, strength, text_value,
                 json.dumps(signal, sort_keys=True), current),
            )
            db.execute(
                "INSERT INTO candidates(id,session_id,signal_id,dedupe_key,title,score,explanation,"
                "source_kind,state,capture_requested_at,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (candidate_id, session["id"], signal_id, dedupe_key, title, score, explanation,
                 kind, state, current if state == "capture_requested" else None, current, current),
            )
        if state == "capture_requested":
            candidate = self.state.one("SELECT * FROM candidates WHERE id=?", (candidate_id,))
            try:
                self.capture.request_capture(candidate)
            except Exception:
                self.state.execute("UPDATE candidates SET state='capture_failed',updated_at=? WHERE id=?",
                                   (now(), candidate_id))
                raise
        return candidate_id, state == "capture_requested"

    def match_files(self):
        matches = []
        for video in discover_completed_files(self.state, self.config):
            file_time = int(video["mtime_ns"] / 1_000_000_000)
            candidate = self.state.one(
                "SELECT * FROM candidates WHERE state='capture_requested' "
                "AND capture_requested_at BETWEEN ? AND ? "
                "ORDER BY capture_requested_at,id LIMIT 1",
                (file_time - 600, file_time + 5),
            )
            if not candidate:
                continue
            captured_ms = int(video["mtime_ns"] / 1_000_000)
            duration = video["duration"] or 90
            with self.state.transaction() as db:
                db.execute(
                    "UPDATE candidates SET state='captured',captured_at_ms=?,local_path=?,duration_seconds=?,"
                    "size_bytes=?,sha256=?,updated_at=? WHERE id=? AND state='capture_requested'",
                    (captured_ms, video["path"], duration, video["size"], video["sha256"], now(), candidate["id"]),
                )
                db.execute("UPDATE file_observations SET matched_candidate_id=?,updated_at=? WHERE path=?",
                           (candidate["id"], now(), video["path"]))
            matches.append(candidate["id"])
        return matches

    def decide(self, candidate_id, approved, title=None, actor="local_creator"):
        row = self.state.one("SELECT * FROM candidates WHERE id=?", (candidate_id,))
        if not row or row["state"] != "captured":
            raise ValueError("Only captured, undecided clips can be reviewed.")
        new_state = "approved" if approved else "rejected"
        self.state.execute(
            "UPDATE candidates SET state=?,title=?,decision_actor=?,decided_at=?,updated_at=? WHERE id=?",
            (new_state, str(title or row["title"]).strip()[:200], actor[:120], now(), now(), candidate_id),
        )
        self.sync_candidate(candidate_id)

    def sync_sessions(self):
        if not self.questlog:
            return
        for row in self.state.all("SELECT * FROM sessions WHERE remote_synced=0 ORDER BY created_at"):
            if row["status"] == "active":
                self.questlog.start_session(row, self.config.feed_limit)
            else:
                self.questlog.start_session(row, self.config.feed_limit)
                self.questlog.complete_session(row)
            self.state.execute("UPDATE sessions SET remote_synced=1,updated_at=? WHERE id=?", (now(), row["id"]))

    def sync_candidate(self, candidate_id):
        if not self.questlog:
            return
        candidate = self.state.one("SELECT * FROM candidates WHERE id=?", (candidate_id,))
        session = self.state.one("SELECT * FROM sessions WHERE id=?", (candidate["session_id"],))
        if candidate["state"] not in {"captured", "approved", "rejected"}:
            return
        response = self.questlog.create_clip(candidate, session)
        result = response.get("result") or {}
        self.state.execute("UPDATE candidates SET remote_state=?,remote_public_id=?,updated_at=? WHERE id=?",
                           (result.get("state"), result.get("public_id"), now(), candidate_id))

    def run_once(self):
        self.sync_sessions()
        matches = self.match_files()
        for candidate_id in matches:
            self.sync_candidate(candidate_id)
        return {"matched": matches}
