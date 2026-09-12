import unittest

from sqlalchemy import create_engine, text

from app.warden.contracts import WardenContractError
from app.warden.usage import complete_usage_reservation, reserve_agent_usage


class _SqliteCompat:
    def __init__(self, connection):
        self.connection = connection

    def execute(self, statement, parameters=None):
        return self.connection.execute(
            text(str(statement).replace("FOR UPDATE", "")), parameters or {}
        )


class WardenUsageTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        with self.engine.begin() as connection:
            connection.execute(text("""CREATE TABLE warden_agent_entitlements (
                id INTEGER PRIMARY KEY,entitlement_id TEXT,human_actor_id TEXT,
                agent_ids_json TEXT,status TEXT,period_start INTEGER,period_end INTEGER,
                request_limit INTEGER,input_token_limit INTEGER,output_token_limit INTEGER,
                spend_limit_micros INTEGER)"""))
            connection.execute(text("""CREATE TABLE warden_model_rates (
                id INTEGER PRIMARY KEY,model TEXT,input_micros_per_million INTEGER,
                output_micros_per_million INTEGER,state TEXT,effective_at INTEGER)"""))
            connection.execute(text("""CREATE TABLE warden_global_spend_limits (
                id INTEGER PRIMARY KEY,period_start INTEGER,period_end INTEGER,
                spend_limit_micros INTEGER,state TEXT)"""))
            connection.execute(text("""CREATE TABLE warden_agent_jobs (
                id INTEGER PRIMARY KEY,job_id TEXT,human_actor_id TEXT)"""))
            connection.execute(text("""CREATE TABLE warden_agent_job_state_events (
                id INTEGER PRIMARY KEY,job_id TEXT,state TEXT)"""))
            connection.execute(text("""CREATE TABLE warden_agent_usage_reservations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,reservation_id TEXT,idempotency_key TEXT,
                entitlement_id TEXT,human_actor_id TEXT,agent_id TEXT,model TEXT,job_id TEXT,
                reserved_input_tokens INTEGER,reserved_output_tokens INTEGER,
                reserved_cost_micros INTEGER,actual_input_tokens INTEGER,
                actual_output_tokens INTEGER,actual_cost_micros INTEGER,state TEXT,
                created_at INTEGER,updated_at INTEGER)"""))
            connection.execute(text("""INSERT INTO warden_agent_entitlements VALUES
                (1,'ent-1','human:7','[\"creator-copilot\"]','active',900,2000,
                 2,100000,20000,1000000)"""))
            connection.execute(text("""INSERT INTO warden_model_rates VALUES
                (1,'approved-model',250000,2000000,'approved',900)"""))
            connection.execute(text("""INSERT INTO warden_global_spend_limits VALUES
                (1,900,2000,5000000,'active')"""))

    def test_reservation_is_idempotent_and_reconciles_actual_usage(self):
        with self.engine.begin() as raw:
            connection = _SqliteCompat(raw)
            first = reserve_agent_usage(
                connection, human_actor_id="human:7", agent_id="creator-copilot",
                model="approved-model", idempotency_key="a" * 64,
                payload_bytes=1000, maximum_output_tokens=1000, now=1000,
            )
            repeated = reserve_agent_usage(
                connection, human_actor_id="human:7", agent_id="creator-copilot",
                model="approved-model", idempotency_key="a" * 64,
                payload_bytes=9999, maximum_output_tokens=9999, now=1000,
            )
            self.assertEqual(first, repeated)
            complete_usage_reservation(
                connection, reservation_id=first.reservation_id,
                actual_input_tokens=500, actual_output_tokens=250, now=1001,
            )
            state = raw.execute(text(
                "SELECT state FROM warden_agent_usage_reservations"
            )).scalar()
            self.assertEqual(state, "completed")

    def test_request_limit_is_checked_before_model_use(self):
        with self.engine.begin() as raw:
            connection = _SqliteCompat(raw)
            for key in ("a" * 64, "b" * 64):
                reserve_agent_usage(
                    connection, human_actor_id="human:7",
                    agent_id="creator-copilot", model="approved-model",
                    idempotency_key=key, payload_bytes=100,
                    maximum_output_tokens=100, now=1000,
                )
            with self.assertRaisesRegex(WardenContractError, "allowance"):
                reserve_agent_usage(
                    connection, human_actor_id="human:7",
                    agent_id="creator-copilot", model="approved-model",
                    idempotency_key="c" * 64, payload_bytes=100,
                    maximum_output_tokens=100, now=1000,
                )

    def test_agent_lane_and_global_spend_cap_fail_closed(self):
        with self.engine.begin() as raw:
            connection = _SqliteCompat(raw)
            with self.assertRaisesRegex(WardenContractError, "does not include"):
                reserve_agent_usage(
                    connection, human_actor_id="human:7",
                    agent_id="game-intelligence", model="approved-model",
                    idempotency_key="d" * 64, payload_bytes=100,
                    maximum_output_tokens=100, now=1000,
                )
            raw.execute(text(
                "UPDATE warden_global_spend_limits SET spend_limit_micros=1"
            ))
            with self.assertRaisesRegex(WardenContractError, "global agent spend"):
                reserve_agent_usage(
                    connection, human_actor_id="human:7",
                    agent_id="creator-copilot", model="approved-model",
                    idempotency_key="e" * 64, payload_bytes=100,
                    maximum_output_tokens=100, now=1000,
                )


if __name__ == "__main__":
    unittest.main()
