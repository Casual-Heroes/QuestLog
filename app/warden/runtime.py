"""Application services for isolated, human-requested Warden jobs."""

from __future__ import annotations

import hashlib
import json
import secrets
import time
from typing import Any, Mapping

from sqlalchemy import text

from .catalog import AGENT_CATALOG
from .context import ContextBoundary
from .contracts import WardenContractError
from .invocation import HumanInvocation, validate_context_access, validate_invocation_start
from .game_data import (
    GAME_SUBJECT_NAMESPACES,
    GameArtifactBinding,
    GameDataSnapshot,
    GameKey,
    load_game_data_snapshots,
    select_latest_approved_snapshot,
    validate_game_analysis_preflight,
)
from .jobs import ClaimedJob, job_idempotency_key
from .lifecycle import AgentState
from .provider import OpenAIResponsesProvider, ProviderConfig
from .routing import authorize_page_action


def _token(prefix: str) -> str:
    return f"{prefix}-{secrets.token_urlsafe(18)}"[:80]


def _digest(value: Mapping[str, Any]) -> str:
    encoded = json.dumps(
        dict(value), sort_keys=True, separators=(",", ":"), ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def build_creator_idea_job(
    db,
    *,
    user_id: int,
    message: str,
    client_request_id: str,
    selected_public_ids: tuple[str, ...] = (),
    now: int | None = None,
) -> dict[str, Any]:
    message = str(message or "").strip()
    if not 2 <= len(message) <= 8_000:
        raise WardenContractError("Ask a question between 2 and 8,000 characters")
    if not client_request_id or len(client_request_id) > 100:
        raise WardenContractError("client_request_id is required")
    selected = tuple(dict.fromkeys(
        str(value or "").strip()[:32] for value in selected_public_ids if value
    ))
    if len(selected) > 20:
        raise WardenContractError("Select no more than 20 ideas")
    params = {"uid": int(user_id)}
    selection_clause = ""
    if selected:
        placeholders = []
        for index, public_id in enumerate(selected):
            key = f"selected_{index}"
            params[key] = public_id
            placeholders.append(f":{key}")
        selection_clause = " AND public_id IN (" + ",".join(placeholders) + ")"
    rows = db.execute(text(f"""
        SELECT public_id,item_type,title,body,source_type,captured_at
        FROM creator_capture_items
        WHERE user_id=:uid AND state IN ('new','saved')
          AND NOT (item_type='clip' AND source_type='media')
          {selection_clause}
        ORDER BY captured_at DESC,id DESC LIMIT 20
    """), params).mappings().all()
    if not rows and selected:
        raise WardenContractError("One or more selected ideas are not available")
    if selected and {row["public_id"] for row in rows} != set(selected):
        raise WardenContractError("One or more selected ideas are not available")

    workspace = None
    streams = ()
    projects = ()
    if not selected:
        workspace = db.execute(text("""
            SELECT mission,audience,content_pillars,primary_platform,
                   weekly_capacity_hours,weekly_stream_goal,weekly_long_goal,
                   weekly_short_goal,weekly_community_goal
            FROM creator_workspaces WHERE user_id=:uid LIMIT 1
        """), {"uid": int(user_id)}).mappings().first()
        streams = db.execute(text("""
            SELECT public_id,title,kind,platform,status,scheduled_at,
                   definition_of_done,notes
            FROM creator_streams
            WHERE user_id=:uid AND status NOT IN ('cancelled','archived')
            ORDER BY COALESCE(scheduled_at,created_at) DESC,id DESC LIMIT 10
        """), {"uid": int(user_id)}).mappings().all()
        projects = db.execute(text("""
            SELECT public_id,title,format,status,audience,promise,notes,due_at
            FROM creator_projects
            WHERE user_id=:uid AND status NOT IN ('archived','published')
            ORDER BY updated_at DESC,id DESC LIMIT 10
        """), {"uid": int(user_id)}).mappings().all()
    if not rows and not workspace and not streams and not projects:
        raise WardenContractError("No available CreatorOS context was found")

    human_actor_id = f"human:{int(user_id)}"
    references = ["creator-context:overview"]
    if workspace:
        references.append("creator-context:workspace")
    references.extend(f"creator-idea:{row['public_id']}" for row in rows)
    references.extend(f"calendar-plan:{row['public_id']}" for row in streams)
    references.extend(f"creator-project:{row['public_id']}" for row in projects)
    references = tuple(references)
    scopes = ["creator.ideas"]
    tools = ["creator-idea-read"]
    if not selected:
        scopes.extend(("creator.calendar", "creator.projects", "creator.rhythm"))
        tools.extend(("creator-calendar-read", "creator-project-read"))
    boundary = ContextBoundary(
        principal_id=human_actor_id,
        tenant_id=f"user:{int(user_id)}",
        workspace_id=f"creator-workspace:{int(user_id)}",
        product_area="creatoros",
        subject_namespace=f"creator:{int(user_id)}",
        data_scopes=tuple(scopes),
        resource_references=references,
    )
    action = authorize_page_action("creator.idea", boundary)
    definition = AGENT_CATALOG[action.agent_id]
    created_at = int(now or time.time())
    invocation = HumanInvocation.create(
        definition=definition,
        invocation_id=_token("inv"),
        human_actor_id=human_actor_id,
        authentication_context_id=_token("auth"),
        workflow_id=action.workflow_id,
        user_intent=message,
        requested_scopes=boundary.data_scopes,
        requested_tools=tuple(tools),
        resource_references=boundary.resource_references,
        context_boundary=boundary,
        created_at=created_at,
        expires_at=created_at + 600,
    )
    context_items = [{
        "reference_id": "creator-context:overview",
        "kind": "creator_context",
        "title": "CreatorOS context selected by the user",
        "selection_mode": "specific_ideas" if selected else "current_workspace",
    }]
    for row in rows:
        item = {
            "reference_id": f"creator-idea:{row['public_id']}",
            "kind": "creator_idea",
            "title": str(row.get("title") or "")[:200],
            "body": str(row.get("body") or "")[:4000],
            "idea_type": str(row.get("item_type") or "")[:32],
            "captured_at": int(row.get("captured_at") or 0),
        }
        item["evidence_digest"] = _digest(item)
        context_items.append(item)
    if workspace:
        item = {
            "reference_id": "creator-context:workspace",
            "kind": "operating_rhythm",
            **{key: workspace.get(key) for key in workspace.keys()},
        }
        item["evidence_digest"] = _digest(item)
        context_items.append(item)
    for row in streams:
        item = {
            "reference_id": f"calendar-plan:{row['public_id']}",
            "kind": "calendar_plan",
            **{key: row.get(key) for key in row.keys() if key != "public_id"},
        }
        item["evidence_digest"] = _digest(item)
        context_items.append(item)
    for row in projects:
        item = {
            "reference_id": f"creator-project:{row['public_id']}",
            "kind": "creator_project",
            **{key: row.get(key) for key in row.keys() if key != "public_id"},
        }
        item["evidence_digest"] = _digest(item)
        context_items.append(item)
    context_items[0]["included_reference_ids"] = [
        item["reference_id"] for item in context_items[1:]
    ]
    context_items[0]["evidence_digest"] = _digest(context_items[0])
    payload = {
        "schema_version": "warden-job-v1",
        "agent_id": definition.manifest.agent_id,
        "definition_digest": definition.digest,
        "invocation": invocation.canonical_payload(),
        "context_boundary": boundary.canonical_payload(),
        "user_message": message,
        "grounded_context": context_items,
    }
    return {
        "job_id": _token("job"),
        "request_id": _token("request"),
        "invocation": invocation,
        "boundary": boundary,
        "payload": payload,
        "idempotency_key": job_idempotency_key(
            human_actor_id=human_actor_id,
            invocation_id="creator-idea",
            client_request_id=client_request_id,
        ),
    }


def build_boss_matchup_job(
    *,
    user_id: int,
    message: str,
    client_request_id: str,
    game_key: GameKey,
    boss_key: str,
    matchup: Mapping[str, Any],
    selected_snapshot: GameDataSnapshot,
    available_snapshots: tuple[GameDataSnapshot, ...],
    now: int | None = None,
) -> dict[str, Any]:
    message = str(message or "").strip()
    if not 2 <= len(message) <= 8_000:
        raise WardenContractError("Ask a question between 2 and 8,000 characters")
    if not client_request_id or len(client_request_id) > 100:
        raise WardenContractError("client_request_id is required")
    boss_key = str(boss_key or "").strip()[:160]
    if not boss_key:
        raise WardenContractError("boss_key is required")
    release_digest = str(matchup.get("release_payload_digest") or "")
    boss_reference_id = hashlib.sha256(
        (game_key.value + "|" + boss_key).encode("utf-8")
    ).hexdigest()[:32]
    references = (f"boss:{boss_reference_id}", "calculator:boss-matchup")
    human_actor_id = f"human:{int(user_id)}"
    boundary = ContextBoundary(
        principal_id=human_actor_id, tenant_id=f"user:{int(user_id)}",
        workspace_id=f"game-workspace:{int(user_id)}",
        product_area="gaming",
        subject_namespace=GAME_SUBJECT_NAMESPACES[game_key],
        data_scopes=("gaming.boss-matchups", "gaming.catalog"),
        resource_references=references,
    )
    artifacts = (
        GameArtifactBinding(
            "boss", boss_reference_id, game_key,
            snapshot_payload_digest=release_digest,
        ),
        GameArtifactBinding(
            "calculator", "boss-matchup", game_key,
            snapshot_payload_digest=release_digest,
        ),
    )
    validate_game_analysis_preflight(
        boundary=boundary, game_key=game_key,
        selected_snapshot=selected_snapshot,
        available_snapshots=available_snapshots, artifacts=artifacts,
        required_artifact_types=("boss", "calculator"),
    )
    action = authorize_page_action("boss-matchup.review", boundary)
    definition = AGENT_CATALOG[action.agent_id]
    created_at = int(now or time.time())
    invocation = HumanInvocation.create(
        definition=definition, invocation_id=_token("inv"),
        human_actor_id=human_actor_id, authentication_context_id=_token("auth"),
        workflow_id=action.workflow_id, user_intent=message,
        requested_scopes=boundary.data_scopes,
        requested_tools=("boss-matchup-read",),
        resource_references=boundary.resource_references,
        context_boundary=boundary, created_at=created_at,
        expires_at=created_at + 600,
    )
    safe_matchup = {
        "reference_id": f"boss:{boss_reference_id}",
        "kind": "boss_matchup",
        "boss_key": boss_key,
        "game_key": game_key.value,
        "release_version": selected_snapshot.release_version,
        "release_payload_digest": release_digest,
        "boss": matchup.get("boss"),
        "damage_rows": matchup.get("damage_rows"),
        "status_rows": matchup.get("status_rows"),
        "rankings": tuple(matchup.get("rankings") or ())[:12],
        "equipped": tuple(matchup.get("equipped") or ())[:6],
        "calculator_stats": matchup.get("calculator_stats"),
        "journey_cycle": matchup.get("journey_cycle"),
        "combat_profile_complete": matchup.get("combat_profile_complete"),
        "combat_profile_note": matchup.get("combat_profile_note"),
    }
    safe_matchup["evidence_digest"] = _digest(safe_matchup)
    calculator = {
        "reference_id": "calculator:boss-matchup",
        "kind": "deterministic_calculator",
        "game_key": game_key.value,
        "release_payload_digest": release_digest,
        "method": "QuestLog regulation-backed boss matchup ranking",
    }
    calculator["evidence_digest"] = _digest(calculator)
    payload = {
        "schema_version": "warden-job-v1",
        "agent_id": definition.manifest.agent_id,
        "definition_digest": definition.digest,
        "invocation": invocation.canonical_payload(),
        "context_boundary": boundary.canonical_payload(),
        "user_message": message,
        "grounded_context": [safe_matchup, calculator],
        "game_preflight": {
            "game_key": game_key.value,
            "snapshot_id": selected_snapshot.snapshot_id,
            "payload_digest": selected_snapshot.payload_digest,
        },
    }
    return {
        "job_id": _token("job"), "request_id": _token("request"),
        "invocation": invocation, "boundary": boundary, "payload": payload,
        "idempotency_key": job_idempotency_key(
            human_actor_id=human_actor_id, invocation_id="boss-matchup",
            client_request_id=client_request_id,
        ),
    }


def persist_invocation(connection, invocation: HumanInvocation) -> None:
    connection.execute(text("""
        INSERT INTO warden_invocations
          (invocation_id,invocation_digest,human_actor_id,authentication_context_id,
           context_boundary_digest,isolation_partition,agent_id,agent_version,
           agent_definition_digest,workflow_id,user_intent,requested_scopes_json,
           requested_tools_json,resource_references_json,created_at,expires_at)
        VALUES
          (:id,:digest,:human,:auth,:context,:partition,:agent,:version,
           :definition,:workflow,:intent,:scopes,:tools,:resources,:created,:expires)
    """), {
        "id": invocation.invocation_id,
        "digest": invocation.digest,
        "human": invocation.human_actor_id,
        "auth": invocation.authentication_context_id,
        "context": invocation.context_boundary_digest,
        "partition": invocation.isolation_partition,
        "agent": invocation.agent_id,
        "version": invocation.agent_version,
        "definition": invocation.agent_definition_digest,
        "workflow": invocation.workflow_id,
        "intent": invocation.user_intent,
        "scopes": json.dumps(list(invocation.requested_scopes)),
        "tools": json.dumps(list(invocation.requested_tools)),
        "resources": json.dumps(list(invocation.resource_references)),
        "created": invocation.created_at,
        "expires": invocation.expires_at,
    })


def _restore_boundary(value: Mapping[str, Any]) -> ContextBoundary:
    return ContextBoundary(
        principal_id=value["principal_id"], tenant_id=value["tenant_id"],
        workspace_id=value["workspace_id"], product_area=value["product_area"],
        subject_namespace=value["subject_namespace"],
        data_scopes=tuple(value["data_scopes"]),
        resource_references=tuple(value["resource_references"]),
    )


def _restore_invocation(value: Mapping[str, Any]) -> HumanInvocation:
    return HumanInvocation(
        invocation_id=value["invocation_id"],
        human_actor_id=value["human_actor_id"],
        authentication_context_id=value["authentication_context_id"],
        agent_id=value["agent_id"], agent_version=value["agent_version"],
        agent_definition_digest=value["agent_definition_digest"],
        workflow_id=value["workflow_id"], user_intent=value["user_intent"],
        requested_scopes=tuple(value["requested_scopes"]),
        requested_tools=tuple(value["requested_tools"]),
        resource_references=tuple(value["resource_references"]),
        context_boundary_digest=value["context_boundary_digest"],
        isolation_partition=value["isolation_partition"],
        created_at=int(value["created_at"]), expires_at=int(value["expires_at"]),
    )


def process_claimed_job(
    claimed: ClaimedJob,
    *,
    provider: OpenAIResponsesProvider | None = None,
    agent_state: AgentState = AgentState.DISABLED,
    now: int | None = None,
) -> dict[str, Any]:
    payload = dict(claimed.payload)
    if payload.get("schema_version") != "warden-job-v1":
        raise WardenContractError("job payload schema is not supported")
    definition = AGENT_CATALOG.get(str(payload.get("agent_id") or ""))
    if definition is None or payload.get("definition_digest") != definition.digest:
        raise WardenContractError("job agent definition is invalid")
    boundary = _restore_boundary(payload["context_boundary"])
    invocation = _restore_invocation(payload["invocation"])
    if claimed.human_actor_id != invocation.human_actor_id:
        raise WardenContractError("claimed job belongs to a different human")
    if claimed.isolation_partition != invocation.isolation_partition:
        raise WardenContractError("claimed job belongs to a different partition")
    validate_context_access(invocation, boundary)
    validate_invocation_start(
        invocation, definition, agent_state=agent_state,
        now=int(now or time.time()),
    )
    grounded_context = tuple(payload.get("grounded_context") or ())
    grounded_reference_ids = tuple(
        str(item.get("reference_id") or "") for item in grounded_context
    )
    if not grounded_context or len(set(grounded_reference_ids)) != len(grounded_reference_ids):
        raise WardenContractError("job grounded context is empty or duplicated")
    if not set(grounded_reference_ids).issubset(invocation.resource_references):
        raise WardenContractError("job grounded context exceeds the approved resources")
    for item in grounded_context:
        expected = str(item.get("evidence_digest") or "")
        unsigned = {key: value for key, value in item.items() if key != "evidence_digest"}
        if expected != _digest(unsigned):
            raise WardenContractError("job grounded evidence digest does not match")
    model_provider = provider or OpenAIResponsesProvider(ProviderConfig.from_environment())
    result = model_provider.answer(
        definition=definition,
        invocation=invocation,
        user_message=str(payload["user_message"]),
        grounded_context=grounded_context,
    )
    context_by_reference = {
        item["reference_id"]: item for item in payload["grounded_context"]
    }
    citations = [
        {
            "reference_id": reference_id,
            "title": context_by_reference[reference_id].get("title") or reference_id,
            "evidence_digest": context_by_reference[reference_id]["evidence_digest"],
        }
        for reference_id in result.used_reference_ids
    ]
    return {
        "answer": result.answer,
        "citations": citations,
        "suggested_changes": list(result.suggested_changes),
        "provider_response_id": result.response_id,
        "model_version": result.model,
        "input_tokens": result.input_tokens,
        "output_tokens": result.output_tokens,
    }


def validate_current_game_preflight(connection, payload: Mapping[str, Any]) -> None:
    preflight = payload.get("game_preflight")
    if not preflight:
        return
    try:
        game_key = GameKey(str(preflight["game_key"]))
    except (KeyError, ValueError) as error:
        raise WardenContractError("job game preflight is invalid") from error
    snapshots = load_game_data_snapshots(connection, game_key)
    latest = select_latest_approved_snapshot(game_key, snapshots)
    if preflight.get("snapshot_id") != latest.snapshot_id:
        raise WardenContractError("job game snapshot is no longer current")
    if preflight.get("payload_digest") != latest.payload_digest:
        raise WardenContractError("job game snapshot digest is no longer current")
    for item in payload.get("grounded_context") or ():
        item_game = item.get("game_key")
        if item_game and item_game != game_key.value:
            raise WardenContractError("job evidence crossed into another game lane")
        item_release = item.get("release_payload_digest")
        if item_release and item_release != latest.payload_digest:
            raise WardenContractError("job evidence uses a different game release")
