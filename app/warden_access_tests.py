import json
import unittest

from sqlalchemy import create_engine, text

from app.warden.access import (
    AgentEntitlement, authorize_agent_access, issue_agent_token_pair,
    rotate_refresh_token, token_digest,
)
from app.warden.contracts import WardenContractError


class _SqliteCompat:
    def __init__(self, connection):
        self.connection = connection

    def execute(self, statement, parameters=None):
        sql = str(statement).replace("FOR UPDATE", "")
        return self.connection.execute(text(sql), parameters or {})


class WardenAccessTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        with self.engine.begin() as raw:
            raw.execute(text("""CREATE TABLE warden_agent_entitlements (
                id INTEGER PRIMARY KEY, entitlement_id TEXT, human_actor_id TEXT,
                agent_ids_json TEXT, status TEXT, period_start INTEGER,
                period_end INTEGER, request_limit INTEGER,input_token_limit INTEGER,
                output_token_limit INTEGER,spend_limit_micros INTEGER)"""))
            raw.execute(text("""CREATE TABLE warden_agent_token_families (
                id INTEGER PRIMARY KEY AUTOINCREMENT,family_id TEXT,human_actor_id TEXT,
                entitlement_id TEXT,session_digest TEXT,current_refresh_digest TEXT,
                generation INTEGER,created_at INTEGER,expires_at INTEGER,revoked_at INTEGER)"""))
            raw.execute(text("""CREATE TABLE warden_agent_access_tokens (
                id INTEGER PRIMARY KEY AUTOINCREMENT,access_digest TEXT,family_id TEXT,
                human_actor_id TEXT,entitlement_id TEXT,agent_ids_json TEXT,
                session_digest TEXT,created_at INTEGER,expires_at INTEGER,revoked_at INTEGER)"""))
            raw.execute(text("""CREATE TABLE warden_agent_refresh_token_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,family_id TEXT,generation INTEGER,
                refresh_digest TEXT,state TEXT,created_at INTEGER)"""))
            raw.execute(text("""INSERT INTO warden_agent_entitlements VALUES
                (1,'ent-1','human:7','[\"creator-copilot\"]','active',900,2000,
                 20,100000,100000,1000000)"""))

    def test_tokens_are_stored_only_as_digests_and_bound_to_session(self):
        with self.engine.begin() as raw:
            connection = _SqliteCompat(raw)
            pair = issue_agent_token_pair(
                connection, human_actor_id="human:7",
                session_identifier="session-a", now=1000,
            )
            stored = raw.execute(text(
                "SELECT access_digest FROM warden_agent_access_tokens"
            )).scalar()
            self.assertEqual(stored, token_digest(pair.access_token))
            self.assertNotEqual(stored, pair.access_token)
            authorized = authorize_agent_access(
                connection, access_token=pair.access_token,
                human_actor_id="human:7", session_identifier="session-a",
                required_agent_id="creator-copilot", now=1001,
            )
            self.assertEqual(authorized.human_actor_id, "human:7")
            with self.assertRaisesRegex(WardenContractError, "another session"):
                authorize_agent_access(
                    connection, access_token=pair.access_token,
                    human_actor_id="human:7", session_identifier="session-b",
                    required_agent_id="creator-copilot", now=1001,
                )

    def test_token_cannot_cross_agent_lane(self):
        with self.engine.begin() as raw:
            connection = _SqliteCompat(raw)
            pair = issue_agent_token_pair(
                connection, human_actor_id="human:7",
                session_identifier="session-a", now=1000,
            )
            with self.assertRaisesRegex(WardenContractError, "agent lane"):
                authorize_agent_access(
                    connection, access_token=pair.access_token,
                    human_actor_id="human:7", session_identifier="session-a",
                    required_agent_id="game-intelligence", now=1001,
                )

    def test_refresh_rotates_and_reuse_revokes_whole_family(self):
        with self.engine.begin() as raw:
            connection = _SqliteCompat(raw)
            first = issue_agent_token_pair(
                connection, human_actor_id="human:7",
                session_identifier="session-a", now=1000,
            )
            second = rotate_refresh_token(
                connection, refresh_token=first.refresh_token,
                human_actor_id="human:7", session_identifier="session-a", now=1010,
            )
            self.assertIsNotNone(second)
            self.assertNotEqual(first.refresh_token, second.refresh_token)
            replay = rotate_refresh_token(
                connection, refresh_token=first.refresh_token,
                human_actor_id="human:7", session_identifier="session-a", now=1020,
            )
            self.assertIsNone(replay)
            with self.assertRaisesRegex(WardenContractError, "invalid"):
                authorize_agent_access(
                    connection, access_token=second.access_token,
                    human_actor_id="human:7", session_identifier="session-a",
                    required_agent_id="creator-copilot", now=1021,
                )

    def test_entitlement_contract_rejects_duplicate_agent_lanes(self):
        with self.assertRaises(WardenContractError):
            AgentEntitlement(
                "ent", "human:7", ("creator-copilot", "creator-copilot"),
                1, 2, 1, 1, 1, 1,
            )


if __name__ == "__main__":
    unittest.main()
