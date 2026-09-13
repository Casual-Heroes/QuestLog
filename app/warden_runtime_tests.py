import time
import unittest

from sqlalchemy import create_engine, text

from app.warden.catalog import AGENT_CATALOG
from app.warden.contracts import WardenContractError
from app.warden.jobs import ClaimedJob
from app.warden.lifecycle import AgentState
from app.warden.provider import ProviderResult
from app.warden.runtime import build_creator_idea_job, process_claimed_job


class _FakeProvider:
    def answer(self, *, definition, invocation, user_message, grounded_context):
        cited = next(
            item["reference_id"] for item in grounded_context
            if item["reference_id"].startswith("creator-idea:")
        )
        return ProviderResult(
            response_id="response-test",
            model="test-model",
            answer="Turn the strongest idea into one specific post.",
            used_reference_ids=(cited,),
            suggested_changes=({
                "title": "Draft one post",
                "description": "Use the first idea as the source and draft one hook.",
            },),
        )


class WardenRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        with self.engine.begin() as connection:
            connection.execute(text("""
                CREATE TABLE creator_capture_items (
                    id INTEGER PRIMARY KEY,
                    public_id TEXT NOT NULL,
                    user_id INTEGER NOT NULL,
                    item_type TEXT NOT NULL,
                    title TEXT,
                    body TEXT,
                    source_type TEXT,
                    captured_at INTEGER NOT NULL,
                    state TEXT NOT NULL
                )
            """))
            connection.execute(text("""
                CREATE TABLE creator_workspaces (
                    user_id INTEGER PRIMARY KEY, mission TEXT, audience TEXT,
                    content_pillars TEXT, primary_platform TEXT,
                    weekly_capacity_hours INTEGER, weekly_stream_goal INTEGER,
                    weekly_long_goal INTEGER, weekly_short_goal INTEGER,
                    weekly_community_goal INTEGER
                )
            """))
            connection.execute(text("""
                CREATE TABLE creator_streams (
                    id INTEGER PRIMARY KEY, public_id TEXT, user_id INTEGER,
                    title TEXT, kind TEXT, platform TEXT, status TEXT,
                    scheduled_at INTEGER, definition_of_done TEXT, notes TEXT,
                    created_at INTEGER
                )
            """))
            connection.execute(text("""
                CREATE TABLE creator_projects (
                    id INTEGER PRIMARY KEY, public_id TEXT, user_id INTEGER,
                    title TEXT, format TEXT, status TEXT, audience TEXT,
                    promise TEXT, notes TEXT, due_at INTEGER,
                    updated_at INTEGER
                )
            """))
            connection.execute(text("""
                INSERT INTO creator_capture_items
                  (id,public_id,user_id,item_type,title,body,source_type,captured_at,state)
                VALUES
                  (1,'mine',7,'note','My idea','A useful creator thought','manual',100,'new'),
                  (2,'other',8,'note','Private idea','Another user owns this','manual',200,'new'),
                  (3,'discarded',7,'note','Old idea','Do not use this','manual',300,'discarded')
            """))

    def test_job_context_contains_only_requesting_users_ideas(self):
        with self.engine.connect() as connection:
            job = build_creator_idea_job(
                connection, user_id=7, message="Give me a quick post",
                client_request_id="client-1", now=1_000,
            )
        self.assertEqual(job["payload"]["agent_id"], "creator-copilot")
        self.assertIn(
            "creator-idea:mine",
            [item["reference_id"] for item in job["payload"]["grounded_context"]],
        )
        self.assertNotIn("Another user", str(job["payload"]))

    def test_explicit_selection_cannot_name_another_users_idea(self):
        with self.engine.connect() as connection:
            with self.assertRaisesRegex(WardenContractError, "not available"):
                build_creator_idea_job(
                    connection, user_id=7, message="Review this",
                    client_request_id="client-2", selected_public_ids=("other",),
                    now=1_000,
                )

    def test_calendar_plan_can_ground_creator_request_without_saved_ideas(self):
        with self.engine.begin() as connection:
            connection.execute(text("DELETE FROM creator_capture_items WHERE user_id=7"))
            connection.execute(text("""
                INSERT INTO creator_streams
                  (id,public_id,user_id,title,kind,platform,status,scheduled_at,
                   definition_of_done,notes,created_at)
                VALUES
                  (1,'plan-one',7,'Fire Giant stream','stream','twitch','planned',
                   1200,'Defeat the Fire Giant','Explain the build',1000)
            """))
        with self.engine.connect() as connection:
            job = build_creator_idea_job(
                connection, user_id=7, message="Give me five posts for this stream",
                client_request_id="client-calendar", now=1_000,
            )
        reference_ids = {
            item["reference_id"] for item in job["payload"]["grounded_context"]
        }
        self.assertIn("calendar-plan:plan-one", reference_ids)
        self.assertIn("creator.calendar", job["boundary"].data_scopes)

    def test_claimed_job_rejects_cross_partition_processing(self):
        with self.engine.connect() as connection:
            job = build_creator_idea_job(
                connection, user_id=7, message="Review my idea",
                client_request_id="client-3", now=1_000,
            )
        claimed = ClaimedJob(
            job_id=job["job_id"], request_id=job["request_id"],
            invocation_id=job["invocation"].invocation_id,
            human_actor_id="human:7", isolation_partition="0" * 64,
            payload=job["payload"], worker_id="worker:test",
            lease_expires_at=1_200, expires_at=1_600,
        )
        with self.assertRaisesRegex(WardenContractError, "different partition"):
            process_claimed_job(
                claimed, provider=_FakeProvider(), agent_state=AgentState.ENABLED,
                now=1_001,
            )

    def test_valid_claimed_job_returns_cited_draft_without_mutation(self):
        with self.engine.connect() as connection:
            job = build_creator_idea_job(
                connection, user_id=7, message="Give me a quick post",
                client_request_id="client-4", now=1_000,
            )
        claimed = ClaimedJob(
            job_id=job["job_id"], request_id=job["request_id"],
            invocation_id=job["invocation"].invocation_id,
            human_actor_id="human:7",
            isolation_partition=job["boundary"].isolation_partition,
            payload=job["payload"], worker_id="worker:test",
            lease_expires_at=1_200, expires_at=1_600,
        )
        result = process_claimed_job(
            claimed, provider=_FakeProvider(), agent_state=AgentState.ENABLED,
            now=1_001,
        )
        self.assertEqual(result["citations"][0]["reference_id"], "creator-idea:mine")
        self.assertEqual(result["provider_response_id"], "response-test")
        self.assertEqual(len(result["suggested_changes"]), 1)

    def test_worker_fails_closed_without_persisted_enabled_state(self):
        with self.engine.connect() as connection:
            job = build_creator_idea_job(
                connection, user_id=7, message="Review my idea",
                client_request_id="client-5", now=1_000,
            )
        claimed = ClaimedJob(
            job_id=job["job_id"], request_id=job["request_id"],
            invocation_id=job["invocation"].invocation_id,
            human_actor_id="human:7",
            isolation_partition=job["boundary"].isolation_partition,
            payload=job["payload"], worker_id="worker:test",
            lease_expires_at=1_200, expires_at=1_600,
        )
        with self.assertRaisesRegex(WardenContractError, "not available"):
            process_claimed_job(claimed, provider=_FakeProvider(), now=1_001)


if __name__ == "__main__":
    unittest.main()
