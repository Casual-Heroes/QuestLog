"""Private, human-reviewed route research and authoring foundation.

This module deliberately contains no crawler, model provider, or publishing
worker.  It stores research proposals and evidence in release-pinned game
partitions so ER and ERR cannot silently share route knowledge.
"""

from __future__ import annotations

import ipaddress
import hashlib
import json
import secrets
import time
from urllib.parse import urlparse

from sqlalchemy import text
from app.public_errors import PublicInputError


SCHEMA_VERSION = "soulslike.route-studio.v1"
GAME_RELEASES = {
    "elden_ring": "1.17",
    "err": "2.3.4.1",
}
GAME_LABELS = {
    "elden_ring": "Elden Ring",
    "err": "Elden Ring Reforged",
}
ACQUISITION_MODES = frozenset({"manual_url", "api", "feed", "licensed_dataset"})


DDL = (
    """
    CREATE TABLE IF NOT EXISTS sl_route_sources (
      id BIGINT NOT NULL AUTO_INCREMENT,
      public_id VARCHAR(32) NOT NULL,
      domain VARCHAR(253) NOT NULL,
      display_name VARCHAR(160) NOT NULL,
      acquisition_mode VARCHAR(32) NOT NULL,
      approval_state VARCHAR(24) NOT NULL DEFAULT 'proposed',
      commercial_permission VARCHAR(24) NOT NULL DEFAULT 'unconfirmed',
      terms_url VARCHAR(1000) NULL,
      license_name VARCHAR(120) NULL,
      allowed_games_json TEXT NOT NULL,
      retention_notes VARCHAR(1000) NULL,
      approved_by INT NULL,
      approved_at BIGINT NULL,
      created_by INT NOT NULL,
      created_at BIGINT NOT NULL,
      updated_at BIGINT NOT NULL,
      PRIMARY KEY (id),
      UNIQUE KEY uq_sl_route_source_public (public_id),
      UNIQUE KEY uq_sl_route_source_domain_mode (domain, acquisition_mode),
      INDEX idx_sl_route_source_review (approval_state, updated_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS sl_route_research_jobs (
      id BIGINT NOT NULL AUTO_INCREMENT,
      public_id VARCHAR(32) NOT NULL,
      game_key VARCHAR(32) NOT NULL,
      game_release VARCHAR(64) NOT NULL,
      title VARCHAR(240) NOT NULL,
      research_question VARCHAR(2000) NOT NULL,
      state VARCHAR(24) NOT NULL DEFAULT 'draft',
      maximum_sources SMALLINT NOT NULL DEFAULT 5,
      maximum_input_tokens INT NOT NULL DEFAULT 30000,
      maximum_output_tokens INT NOT NULL DEFAULT 3000,
      used_input_tokens INT NOT NULL DEFAULT 0,
      used_output_tokens INT NOT NULL DEFAULT 0,
      external_access_enabled TINYINT(1) NOT NULL DEFAULT 0,
      model_access_enabled TINYINT(1) NOT NULL DEFAULT 0,
      created_by INT NOT NULL,
      created_at BIGINT NOT NULL,
      updated_at BIGINT NOT NULL,
      PRIMARY KEY (id),
      UNIQUE KEY uq_sl_route_job_public (public_id),
      UNIQUE KEY uq_sl_route_job_partition (id, game_key, game_release),
      CONSTRAINT chk_sl_route_job_lane CHECK (
        (game_key='elden_ring' AND game_release='1.17') OR
        (game_key='err' AND game_release='2.3.4.1')
      ),
      INDEX idx_sl_route_job_lane (game_key, game_release, state, updated_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS sl_route_job_sources (
      job_id BIGINT NOT NULL,
      source_id BIGINT NOT NULL,
      created_at BIGINT NOT NULL,
      PRIMARY KEY (job_id, source_id),
      INDEX idx_sl_route_job_source (source_id, job_id),
      CONSTRAINT fk_sl_route_job_source_job FOREIGN KEY (job_id)
        REFERENCES sl_route_research_jobs (id),
      CONSTRAINT fk_sl_route_job_source_source FOREIGN KEY (source_id)
        REFERENCES sl_route_sources (id)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS sl_route_claims (
      id BIGINT NOT NULL AUTO_INCREMENT,
      public_id VARCHAR(32) NOT NULL,
      job_id BIGINT NOT NULL,
      game_key VARCHAR(32) NOT NULL,
      game_release VARCHAR(64) NOT NULL,
      source_id BIGINT NULL,
      source_url VARCHAR(1500) NULL,
      claim_type VARCHAR(48) NOT NULL,
      claim_text VARCHAR(2000) NOT NULL,
      verification_state VARCHAR(24) NOT NULL DEFAULT 'unverified',
      verification_notes VARCHAR(2000) NULL,
      source_accessed_at BIGINT NULL,
      created_by INT NOT NULL,
      verified_by INT NULL,
      verified_at BIGINT NULL,
      created_at BIGINT NOT NULL,
      updated_at BIGINT NOT NULL,
      PRIMARY KEY (id),
      UNIQUE KEY uq_sl_route_claim_public (public_id),
      CONSTRAINT chk_sl_route_claim_lane CHECK (
        (game_key='elden_ring' AND game_release='1.17') OR
        (game_key='err' AND game_release='2.3.4.1')
      ),
      CONSTRAINT fk_sl_route_claim_job FOREIGN KEY
        (job_id, game_key, game_release)
        REFERENCES sl_route_research_jobs (id, game_key, game_release),
      CONSTRAINT fk_sl_route_claim_source FOREIGN KEY (source_id)
        REFERENCES sl_route_sources (id),
      INDEX idx_sl_route_claim_lane
        (game_key, game_release, verification_state, updated_at),
      INDEX idx_sl_route_claim_job (job_id, created_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS sl_routes (
      id BIGINT NOT NULL AUTO_INCREMENT,
      public_id VARCHAR(32) NOT NULL,
      game_key VARCHAR(32) NOT NULL,
      game_release VARCHAR(64) NOT NULL,
      title VARCHAR(240) NOT NULL,
      purpose VARCHAR(1000) NOT NULL,
      route_type VARCHAR(48) NOT NULL,
      spoiler_level VARCHAR(24) NOT NULL DEFAULT 'minimal',
      difficulty VARCHAR(24) NOT NULL DEFAULT 'unrated',
      estimated_minutes SMALLINT NULL,
      publication_state VARCHAR(24) NOT NULL DEFAULT 'draft',
      source_job_id BIGINT NULL,
      authored_by INT NOT NULL,
      reviewed_by INT NULL,
      reviewed_at BIGINT NULL,
      published_at BIGINT NULL,
      created_at BIGINT NOT NULL,
      updated_at BIGINT NOT NULL,
      PRIMARY KEY (id),
      UNIQUE KEY uq_sl_route_public (public_id),
      CONSTRAINT chk_sl_route_lane CHECK (
        (game_key='elden_ring' AND game_release='1.17') OR
        (game_key='err' AND game_release='2.3.4.1')
      ),
      CONSTRAINT fk_sl_route_source_job FOREIGN KEY
        (source_job_id, game_key, game_release)
        REFERENCES sl_route_research_jobs (id, game_key, game_release),
      INDEX idx_sl_route_catalog
        (game_key, game_release, publication_state, updated_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS sl_route_steps (
      id BIGINT NOT NULL AUTO_INCREMENT,
      route_id BIGINT NOT NULL,
      step_number SMALLINT NOT NULL,
      start_landmark VARCHAR(240) NOT NULL,
      destination VARCHAR(240) NOT NULL,
      original_directions TEXT NOT NULL,
      prerequisites TEXT NULL,
      expected_reward VARCHAR(1000) NULL,
      build_reason VARCHAR(1000) NULL,
      risk_level VARCHAR(24) NOT NULL DEFAULT 'unrated',
      verification_state VARCHAR(24) NOT NULL DEFAULT 'unverified',
      created_at BIGINT NOT NULL,
      updated_at BIGINT NOT NULL,
      PRIMARY KEY (id),
      UNIQUE KEY uq_sl_route_step (route_id, step_number),
      CONSTRAINT fk_sl_route_step_route FOREIGN KEY (route_id)
        REFERENCES sl_routes (id),
      INDEX idx_sl_route_step_review (route_id, verification_state)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS sl_route_reviews (
      id BIGINT NOT NULL AUTO_INCREMENT,
      route_id BIGINT NOT NULL,
      review_type VARCHAR(32) NOT NULL,
      decision VARCHAR(24) NOT NULL,
      notes VARCHAR(2000) NOT NULL,
      reviewer_id INT NOT NULL,
      created_at BIGINT NOT NULL,
      PRIMARY KEY (id),
      CONSTRAINT fk_sl_route_review_route FOREIGN KEY (route_id)
        REFERENCES sl_routes (id),
      INDEX idx_sl_route_review (route_id, created_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
    """
    CREATE TABLE IF NOT EXISTS sl_route_audit_events (
      id BIGINT NOT NULL AUTO_INCREMENT,
      event_id VARCHAR(32) NOT NULL,
      actor_id INT NOT NULL,
      action VARCHAR(64) NOT NULL,
      subject_type VARCHAR(48) NOT NULL,
      subject_id VARCHAR(32) NOT NULL,
      game_key VARCHAR(32) NULL,
      game_release VARCHAR(64) NULL,
      details_json TEXT NOT NULL,
      prior_digest CHAR(64) NOT NULL,
      event_digest CHAR(64) NOT NULL,
      created_at BIGINT NOT NULL,
      PRIMARY KEY (id),
      UNIQUE KEY uq_sl_route_audit_event (event_id),
      UNIQUE KEY uq_sl_route_audit_digest (event_digest),
      INDEX idx_sl_route_audit_subject (subject_type, subject_id, created_at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
    """,
)


def _public_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_urlsafe(12)[:16]}"


def _clean(value, limit: int, *, required: bool = False) -> str:
    cleaned = " ".join(str(value or "").strip().split())[:limit]
    if required and not cleaned:
        raise PublicInputError("A required value is missing.")
    return cleaned


def validate_game_release(game_key, game_release):
    game = _clean(game_key, 32, required=True)
    release = _clean(game_release, 64, required=True)
    expected = GAME_RELEASES.get(game)
    if not expected:
        raise PublicInputError("Only Elden Ring and Elden Ring Reforged are available.")
    if release != expected:
        raise PublicInputError(f"{GAME_LABELS[game]} research must use release {expected}.")
    return game, release


def normalize_source_domain(value):
    raw = _clean(value, 1000, required=True)
    parsed = urlparse(raw if "://" in raw else f"https://{raw}")
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise PublicInputError("Enter a valid HTTP or HTTPS domain.")
    host = parsed.hostname.rstrip(".").lower()
    if host == "localhost" or host.endswith(".local"):
        raise PublicInputError("Private and local sources are not permitted.")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        address = None
    if address and not address.is_global:
        raise PublicInputError("Private and local sources are not permitted.")
    return host


def ensure_schema(db):
    for statement in DDL:
        db.execute(text(statement))


def _append_audit(db, *, actor_id, action, subject_type, subject_id,
                  game_key=None, game_release=None, details=None, created_at=None):
    """Append a hash-chained event; no application update/delete path exists."""
    now = int(created_at or time.time())
    prior = db.execute(text("""
        SELECT event_digest FROM sl_route_audit_events
        ORDER BY id DESC LIMIT 1 FOR UPDATE
    """)).scalar() or ("0" * 64)
    event_id = _public_id("rra")
    payload = {
        "event_id": event_id,
        "actor_id": int(actor_id),
        "action": action,
        "subject_type": subject_type,
        "subject_id": subject_id,
        "game_key": game_key,
        "game_release": game_release,
        "details": details or {},
        "prior_digest": prior,
        "created_at": now,
    }
    details_json = json.dumps(payload["details"], sort_keys=True, separators=(",", ":"))
    digest_input = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    digest = hashlib.sha256(digest_input.encode("utf-8")).hexdigest()
    db.execute(text("""
        INSERT INTO sl_route_audit_events
          (event_id,actor_id,action,subject_type,subject_id,game_key,
           game_release,details_json,prior_digest,event_digest,created_at)
        VALUES
          (:event_id,:actor_id,:action,:subject_type,:subject_id,:game_key,
           :game_release,:details_json,:prior_digest,:event_digest,:created_at)
    """), {
        **payload,
        "details_json": details_json,
        "event_digest": digest,
    })
    return event_id


def seed_paired_pilot(db, *, owner_id: int):
    now = int(time.time())
    created = []
    for game_key, release in GAME_RELEASES.items():
        title = "New player power route: Limgrave through Margit"
        existing = db.execute(text("""
            SELECT public_id FROM sl_route_research_jobs
            WHERE game_key=:game_key AND game_release=:game_release
              AND title=:title LIMIT 1
        """), {"game_key": game_key, "game_release": release, "title": title}).scalar()
        if existing:
            continue
        public_id = _public_id("rrj")
        db.execute(text("""
            INSERT INTO sl_route_research_jobs
              (public_id,game_key,game_release,title,research_question,state,
               maximum_sources,maximum_input_tokens,maximum_output_tokens,
               external_access_enabled,model_access_enabled,created_by,
               created_at,updated_at)
            VALUES
              (:public_id,:game_key,:game_release,:title,:question,'draft',
               5,30000,3000,0,0,:owner_id,:now,:now)
        """), {
            "public_id": public_id,
            "game_key": game_key,
            "game_release": release,
            "title": title,
            "question": (
                "Document a safe, beginner-friendly progression route from "
                "Limgrave through Margit. Identify upgrade, flask, survivability, "
                "and readiness checkpoints without assuming the other game lane."
            ),
            "owner_id": int(owner_id),
            "now": now,
        })
        _append_audit(
            db,
            actor_id=owner_id,
            action="research-job.created",
            subject_type="research-job",
            subject_id=public_id,
            game_key=game_key,
            game_release=release,
            details={"seed": "paired-limgrave-margit-pilot", "state": "draft"},
            created_at=now,
        )
        created.append(public_id)
    return tuple(created)


def create_source(db, *, owner_id, domain, display_name, acquisition_mode,
                  allowed_games):
    host = normalize_source_domain(domain)
    mode = _clean(acquisition_mode, 32, required=True)
    if mode not in ACQUISITION_MODES:
        raise PublicInputError("Unsupported acquisition method.")
    games = sorted(set(allowed_games or ()))
    if not games or any(game not in GAME_RELEASES for game in games):
        raise PublicInputError("Choose at least one supported game lane.")
    now = int(time.time())
    public_id = _public_id("rrs")
    db.execute(text("""
        INSERT INTO sl_route_sources
          (public_id,domain,display_name,acquisition_mode,approval_state,
           commercial_permission,allowed_games_json,created_by,created_at,updated_at)
        VALUES
          (:public_id,:domain,:display_name,:mode,'proposed','unconfirmed',
           :games,:owner_id,:now,:now)
    """), {
        "public_id": public_id,
        "domain": host,
        "display_name": _clean(display_name, 160, required=True),
        "mode": mode,
        "games": json.dumps(games, separators=(",", ":")),
        "owner_id": int(owner_id),
        "now": now,
    })
    _append_audit(
        db,
        actor_id=owner_id,
        action="source.proposed",
        subject_type="source",
        subject_id=public_id,
        details={"domain": host, "mode": mode, "allowed_games": games},
        created_at=now,
    )
    return public_id


def create_research_job(db, *, owner_id, game_key, game_release, title,
                        research_question, maximum_sources=5,
                        maximum_input_tokens=30000,
                        maximum_output_tokens=3000):
    game, release = validate_game_release(game_key, game_release)
    sources = max(1, min(int(maximum_sources), 10))
    input_tokens = max(1000, min(int(maximum_input_tokens), 100000))
    output_tokens = max(250, min(int(maximum_output_tokens), 10000))
    now = int(time.time())
    public_id = _public_id("rrj")
    db.execute(text("""
        INSERT INTO sl_route_research_jobs
          (public_id,game_key,game_release,title,research_question,state,
           maximum_sources,maximum_input_tokens,maximum_output_tokens,
           external_access_enabled,model_access_enabled,created_by,
           created_at,updated_at)
        VALUES
          (:public_id,:game,:release,:title,:question,'draft',:sources,
           :input_tokens,:output_tokens,0,0,:owner_id,:now,:now)
    """), {
        "public_id": public_id,
        "game": game,
        "release": release,
        "title": _clean(title, 240, required=True),
        "question": _clean(research_question, 2000, required=True),
        "sources": sources,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "owner_id": int(owner_id),
        "now": now,
    })
    _append_audit(
        db,
        actor_id=owner_id,
        action="research-job.created",
        subject_type="research-job",
        subject_id=public_id,
        game_key=game,
        game_release=release,
        details={
            "state": "draft",
            "maximum_sources": sources,
            "maximum_input_tokens": input_tokens,
            "maximum_output_tokens": output_tokens,
        },
        created_at=now,
    )
    return public_id
