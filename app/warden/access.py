"""Paid entitlement and opaque access-token boundary for user agents."""

from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass

from sqlalchemy import text

from .contracts import WardenContractError


ACCESS_TOKEN_SECONDS = 5 * 60
REFRESH_TOKEN_SECONDS = 30 * 24 * 60 * 60
MAXIMUM_CONCURRENT_JOBS = 2


def _opaque_token(prefix: str) -> str:
    return prefix + secrets.token_urlsafe(32)


def token_digest(token: str) -> str:
    return hashlib.sha256(str(token).encode("utf-8")).hexdigest()


def session_digest(session_identifier: str) -> str:
    if not str(session_identifier or "").strip():
        raise WardenContractError("authenticated session binding is required")
    return hashlib.sha256(str(session_identifier).encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class AgentEntitlement:
    entitlement_id: str
    human_actor_id: str
    agent_ids: tuple[str, ...]
    period_start: int
    period_end: int
    request_limit: int
    input_token_limit: int
    output_token_limit: int
    spend_limit_micros: int

    def __post_init__(self):
        if not self.human_actor_id.startswith("human:"):
            raise WardenContractError("entitlement requires a human actor")
        if not self.agent_ids or len(set(self.agent_ids)) != len(self.agent_ids):
            raise WardenContractError("entitlement agent lanes must be present and unique")
        if self.period_end <= self.period_start:
            raise WardenContractError("entitlement period is invalid")
        for value in (
            self.request_limit, self.input_token_limit,
            self.output_token_limit, self.spend_limit_micros,
        ):
            if not isinstance(value, int) or value < 0:
                raise WardenContractError("entitlement limits must be nonnegative integers")


@dataclass(frozen=True)
class AgentTokenPair:
    access_token: str
    refresh_token: str
    access_expires_at: int
    refresh_expires_at: int
    family_id: str


@dataclass(frozen=True)
class AuthorizedAgentAccess:
    human_actor_id: str
    family_id: str
    entitlement_id: str
    agent_ids: tuple[str, ...]
    expires_at: int


def load_active_entitlement(connection, *, human_actor_id: str, now: int) -> AgentEntitlement:
    row = connection.execute(text("""
        SELECT entitlement_id,human_actor_id,agent_ids_json,period_start,period_end,
               request_limit,input_token_limit,output_token_limit,spend_limit_micros
        FROM warden_agent_entitlements
        WHERE human_actor_id=:human AND status='active'
          AND period_start<=:now AND period_end>:now
        ORDER BY period_end DESC,id DESC LIMIT 1
        FOR UPDATE
    """), {"human": human_actor_id, "now": now}).mappings().first()
    if not row:
        raise WardenContractError("A paid agent plan is required")
    import json
    return AgentEntitlement(
        entitlement_id=row["entitlement_id"], human_actor_id=row["human_actor_id"],
        agent_ids=tuple(json.loads(row["agent_ids_json"])),
        period_start=int(row["period_start"]), period_end=int(row["period_end"]),
        request_limit=int(row["request_limit"]),
        input_token_limit=int(row["input_token_limit"]),
        output_token_limit=int(row["output_token_limit"]),
        spend_limit_micros=int(row["spend_limit_micros"]),
    )


def issue_agent_token_pair(
    connection, *, human_actor_id: str, session_identifier: str, now: int
) -> AgentTokenPair:
    entitlement = load_active_entitlement(
        connection, human_actor_id=human_actor_id, now=now
    )
    family_id = "family-" + secrets.token_urlsafe(18)
    access = _opaque_token("wra_")
    refresh = _opaque_token("wrr_")
    access_expires = min(now + ACCESS_TOKEN_SECONDS, entitlement.period_end)
    refresh_expires = min(now + REFRESH_TOKEN_SECONDS, entitlement.period_end)
    binding = session_digest(session_identifier)
    connection.execute(text("""
        INSERT INTO warden_agent_token_families
          (family_id,human_actor_id,entitlement_id,session_digest,
           current_refresh_digest,generation,created_at,expires_at,revoked_at)
        VALUES (:family,:human,:entitlement,:session,:refresh,0,:created,:expires,NULL)
    """), {
        "family": family_id, "human": human_actor_id,
        "entitlement": entitlement.entitlement_id, "session": binding,
        "refresh": token_digest(refresh), "created": now, "expires": refresh_expires,
    })
    _store_access_token(
        connection, access=access, family_id=family_id,
        human_actor_id=human_actor_id, entitlement=entitlement,
        session_binding=binding, created_at=now, expires_at=access_expires,
    )
    return AgentTokenPair(access, refresh, access_expires, refresh_expires, family_id)


def _store_access_token(
    connection, *, access: str, family_id: str, human_actor_id: str,
    entitlement: AgentEntitlement, session_binding: str,
    created_at: int, expires_at: int,
) -> None:
    import json
    connection.execute(text("""
        INSERT INTO warden_agent_access_tokens
          (access_digest,family_id,human_actor_id,entitlement_id,agent_ids_json,
           session_digest,created_at,expires_at,revoked_at)
        VALUES (:digest,:family,:human,:entitlement,:agents,:session,
                :created,:expires,NULL)
    """), {
        "digest": token_digest(access), "family": family_id,
        "human": human_actor_id, "entitlement": entitlement.entitlement_id,
        "agents": json.dumps(list(entitlement.agent_ids)), "session": session_binding,
        "created": created_at, "expires": expires_at,
    })


def rotate_refresh_token(
    connection, *, refresh_token: str, human_actor_id: str,
    session_identifier: str, now: int,
) -> AgentTokenPair | None:
    presented = token_digest(refresh_token)
    row = connection.execute(text("""
        SELECT * FROM warden_agent_token_families
        WHERE human_actor_id=:human AND (
          current_refresh_digest=:digest OR family_id=(
            SELECT family_id FROM warden_agent_refresh_token_events
            WHERE refresh_digest=:digest LIMIT 1
          )
        ) LIMIT 1 FOR UPDATE
    """), {"human": human_actor_id, "digest": presented}).mappings().first()
    if not row:
        raise WardenContractError("refresh token is invalid")
    if row.get("revoked_at") or int(row["expires_at"]) <= now:
        raise WardenContractError("refresh token family is not active")
    if row["session_digest"] != session_digest(session_identifier):
        raise WardenContractError("refresh token belongs to another session")
    if row["current_refresh_digest"] != presented:
        connection.execute(text("""
            UPDATE warden_agent_token_families SET revoked_at=:now
            WHERE family_id=:family AND revoked_at IS NULL
        """), {"now": now, "family": row["family_id"]})
        connection.execute(text("""
            UPDATE warden_agent_access_tokens SET revoked_at=:now
            WHERE family_id=:family AND revoked_at IS NULL
        """), {"now": now, "family": row["family_id"]})
        return None
    entitlement = load_active_entitlement(
        connection, human_actor_id=human_actor_id, now=now
    )
    if entitlement.entitlement_id != row["entitlement_id"]:
        raise WardenContractError("refresh token entitlement changed")
    new_access = _opaque_token("wra_")
    new_refresh = _opaque_token("wrr_")
    access_expires = min(now + ACCESS_TOKEN_SECONDS, entitlement.period_end)
    refresh_expires = min(now + REFRESH_TOKEN_SECONDS, entitlement.period_end)
    connection.execute(text("""
        INSERT INTO warden_agent_refresh_token_events
          (family_id,generation,refresh_digest,state,created_at)
        VALUES (:family,:generation,:digest,'rotated',:created)
    """), {
        "family": row["family_id"], "generation": int(row["generation"]),
        "digest": presented, "created": now,
    })
    connection.execute(text("""
        UPDATE warden_agent_token_families
        SET current_refresh_digest=:digest,generation=generation+1,expires_at=:expires
        WHERE family_id=:family
    """), {
        "digest": token_digest(new_refresh), "expires": refresh_expires,
        "family": row["family_id"],
    })
    connection.execute(text("""
        UPDATE warden_agent_access_tokens SET revoked_at=:now
        WHERE family_id=:family AND revoked_at IS NULL
    """), {"now": now, "family": row["family_id"]})
    _store_access_token(
        connection, access=new_access, family_id=row["family_id"],
        human_actor_id=human_actor_id, entitlement=entitlement,
        session_binding=row["session_digest"], created_at=now,
        expires_at=access_expires,
    )
    return AgentTokenPair(
        new_access, new_refresh, access_expires, refresh_expires, row["family_id"]
    )


def authorize_agent_access(
    connection, *, access_token: str, human_actor_id: str,
    session_identifier: str, required_agent_id: str, now: int,
) -> AuthorizedAgentAccess:
    row = connection.execute(text("""
        SELECT token.*, family.revoked_at AS family_revoked_at
        FROM warden_agent_access_tokens token
        JOIN warden_agent_token_families family ON family.family_id=token.family_id
        WHERE token.access_digest=:digest AND token.human_actor_id=:human
        LIMIT 1
    """), {
        "digest": token_digest(access_token), "human": human_actor_id,
    }).mappings().first()
    if not row or row.get("revoked_at") or row.get("family_revoked_at"):
        raise WardenContractError("agent access token is invalid")
    if int(row["expires_at"]) <= now:
        raise WardenContractError("agent access token expired")
    if row["session_digest"] != session_digest(session_identifier):
        raise WardenContractError("agent access token belongs to another session")
    entitlement = load_active_entitlement(
        connection, human_actor_id=human_actor_id, now=now
    )
    import json
    agent_ids = tuple(json.loads(row["agent_ids_json"]))
    if entitlement.entitlement_id != row["entitlement_id"]:
        raise WardenContractError("agent entitlement changed")
    if required_agent_id not in agent_ids or required_agent_id not in entitlement.agent_ids:
        raise WardenContractError("agent access token does not allow this agent lane")
    return AuthorizedAgentAccess(
        human_actor_id, row["family_id"], entitlement.entitlement_id,
        agent_ids, int(row["expires_at"]),
    )
