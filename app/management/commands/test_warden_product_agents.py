"""Run self-cleaning CreatorOS and game-agent shadow integration tests."""

import secrets
import time

from django.core.management.base import BaseCommand, CommandError
from sqlalchemy import text

from app.db import get_engine
from app.questlog_web.soulslike_database_release import _boss_detail_payload
from app.warden import (
    AgentState, GameKey, ProviderResult, build_boss_matchup_job,
    build_creator_idea_job, claim_next_job, complete_job, current_agent_state,
    enqueue_job, get_agent_definition, load_game_data_snapshots,
    load_job_result, persist_invocation, process_claimed_job,
    select_latest_approved_snapshot,
)


class _GroundedTestProvider:
    def answer(self, *, definition, invocation, user_message, grounded_context):
        reference = next(
            item["reference_id"] for item in grounded_context
            if item.get("kind") not in {"creator_context", "deterministic_calculator"}
        )
        return ProviderResult(
            response_id="shadow-response-" + secrets.token_hex(4),
            model="grounded-shadow-test", answer="Grounded shadow response.",
            used_reference_ids=(reference,), suggested_changes=(),
        )


class Command(BaseCommand):
    help = "Test both product-agent pipelines with real data tools and no external model call."

    def handle(self, *args, **options):
        engine = get_engine()
        now = int(time.time())
        suffix = secrets.token_hex(8)
        test_user = 2_000_000_000
        master_key = secrets.token_bytes(32)
        jobs = []
        capture_id = "shadow-" + suffix
        try:
            with engine.begin() as connection:
                pending = connection.execute(text("""
                    SELECT COUNT(*) FROM warden_agent_jobs j
                    JOIN warden_agent_job_state_events s ON s.id=(
                      SELECT MAX(x.id) FROM warden_agent_job_state_events x
                      WHERE x.job_id=j.job_id
                    ) WHERE s.state IN ('queued','running')
                """)).scalar()
                if pending:
                    raise CommandError("Refusing shadow test while agent jobs are pending")
                for agent_id in ("creator-copilot", "game-intelligence"):
                    state = current_agent_state(connection, get_agent_definition(agent_id))
                    if state is not AgentState.SHADOW:
                        raise CommandError(agent_id + " must be in shadow state")
                connection.execute(text("""
                    INSERT INTO creator_capture_items
                      (public_id,user_id,item_type,title,body,state,source_type,
                       captured_at,created_at,updated_at)
                    VALUES (:public,:uid,'idea','Shadow creator idea',
                            'Turn one boss lesson into a useful post','new','manual',
                            :now,:now,:now)
                """), {"public": capture_id, "uid": test_user, "now": now})
                creator = build_creator_idea_job(
                    connection, user_id=test_user,
                    message="Give me one useful post from this idea",
                    client_request_id="creator-" + suffix, now=now,
                )
                snapshots = load_game_data_snapshots(
                    connection, GameKey.ELDEN_RING_REFORGED
                )
                snapshot = select_latest_approved_snapshot(
                    GameKey.ELDEN_RING_REFORGED, snapshots
                )
                stats = {
                    "vigor": 50, "mind": 20, "endurance": 30, "strength": 40,
                    "dexterity": 20, "intelligence": 10, "faith": 15, "arcane": 10,
                }
                matchup = _boss_detail_payload(
                    "err", "Fire Giant (Mountaintops of the Giants)", stats,
                    weapon_scope="melee", journey_cycle=0,
                )
                game = build_boss_matchup_job(
                    user_id=test_user,
                    message="Why does this matchup make my damage feel low?",
                    client_request_id="game-" + suffix,
                    game_key=GameKey.ELDEN_RING_REFORGED,
                    boss_key="Fire Giant (Mountaintops of the Giants)",
                    matchup=matchup, selected_snapshot=snapshot,
                    available_snapshots=snapshots, now=now,
                )
                for job in (creator, game):
                    persist_invocation(connection, job["invocation"])
                    enqueue_job(
                        connection, job_id=job["job_id"], request_id=job["request_id"],
                        invocation_id=job["invocation"].invocation_id,
                        human_actor_id=job["invocation"].human_actor_id,
                        isolation_partition=job["boundary"].isolation_partition,
                        idempotency_key=job["idempotency_key"], payload=job["payload"],
                        master_key=master_key, queued_at=now, expires_at=now + 600,
                    )
                    jobs.append(job)
            for index, expected in enumerate(jobs):
                with engine.begin() as connection:
                    claimed = claim_next_job(
                        connection, worker_id="worker:product-shadow-test",
                        master_key=master_key, now=now + 1 + index,
                    )
                if not claimed or claimed.job_id != expected["job_id"]:
                    raise CommandError("Worker claimed an unexpected product-agent job")
                result = process_claimed_job(
                    claimed, provider=_GroundedTestProvider(),
                    agent_state=AgentState.SHADOW, now=now + 2 + index,
                )
                with engine.begin() as connection:
                    complete_job(
                        connection, claimed=claimed, result=result,
                        master_key=master_key,
                        provider_response_id=result["provider_response_id"],
                        model_version=result["model_version"],
                        completed_at=now + 3 + index,
                    )
                with engine.connect() as connection:
                    stored = load_job_result(
                        connection, job_id=claimed.job_id,
                        human_actor_id=claimed.human_actor_id,
                        isolation_partition=claimed.isolation_partition,
                        master_key=master_key,
                    )
                    if not stored or not stored.get("citations"):
                        raise CommandError("Grounded result or citation was not stored")
            self.stdout.write(self.style.SUCCESS(
                "CreatorOS context, ERR calculator, game release pinning, encrypted queue, "
                "worker processing, and grounded citations passed"
            ))
        finally:
            with engine.begin() as connection:
                for job in jobs:
                    connection.execute(text(
                        "DELETE FROM warden_agent_job_results WHERE job_id=:job"
                    ), {"job": job["job_id"]})
                    connection.execute(text(
                        "DELETE FROM warden_agent_job_state_events WHERE job_id=:job"
                    ), {"job": job["job_id"]})
                    connection.execute(text(
                        "DELETE FROM warden_agent_jobs WHERE job_id=:job"
                    ), {"job": job["job_id"]})
                    connection.execute(text(
                        "DELETE FROM warden_invocations WHERE invocation_id=:invocation"
                    ), {"invocation": job["invocation"].invocation_id})
                connection.execute(text(
                    "DELETE FROM creator_capture_items WHERE user_id=:uid AND public_id=:public"
                ), {"uid": test_user, "public": capture_id})
