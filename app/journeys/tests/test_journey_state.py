import json
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlsplit

from django.http import Http404
from django.test import Client, RequestFactory, SimpleTestCase, override_settings
from django.urls import resolve, reverse
from sqlalchemy.exc import OperationalError

from app.journeys.state import (
    DDL,
    JourneyStateUnavailable,
    PLAN_COLUMNS,
    SOURCE_SOULSLIKE,
    delete_owned_journey_state,
    load_journey_state,
    mutate_owned_soulslike_plan,
    normalize_plain_text,
    save_owned_soulslike_state,
    validate_state_payload,
)
from app.questlog_web.views_soulslike import (
    _locked_build_journey,
    attach_owned_journey_build,
    builder_journey_context,
    sl_journey_planner,
)


APP_ROOT = Path(__file__).resolve().parents[1]
LEGACY_WEB_ROOT = APP_ROOT.parent / 'questlog_web'
RUN_TEMPLATE = LEGACY_WEB_ROOT / "templates/questlog_web/sl_run_detail.html"
PLANNER_TEMPLATE = (
    APP_ROOT / "templates/questlog_web/sl_journey_planner.html"
)
BUILDER_CONNECTION_TEMPLATE = (
    APP_ROOT / "templates/questlog_web/partials/"
    "builder_journey_connection.html"
)


def _result(row):
    result = MagicMock()
    result.mappings.return_value.first.return_value = row
    return result


def _available_result():
    result = MagicMock()
    result.scalar.return_value = 1
    return result


def _rows_result(rows):
    result = MagicMock()
    result.mappings.return_value.all.return_value = rows
    return result


def _plan_columns_result():
    result = MagicMock()
    result.scalars.return_value = list(PLAN_COLUMNS)
    return result


class JourneyStateServiceTests(SimpleTestCase):
    def test_locked_build_journey_ignores_current_journey_only(self):
        db = MagicMock()
        db.execute.return_value = _rows_result([
            {
                "id": 41,
                "session_token": "Current-Token",
                "build_name": "Current",
                "build_id": 12,
            },
            {
                "id": 42,
                "session_token": "Other-Token",
                "build_name": "Other",
                "build_id": 12,
            },
        ])

        result = _locked_build_journey(
            db,
            user_id=7,
            game="elden_ring",
            game_mode="err",
            build_id=12,
            exclude_session_id=41,
        )

        self.assertEqual(result["session_token"], "Other-Token")
        query = str(db.execute.call_args.args[0])
        self.assertIn("FOR UPDATE", query)
        self.assertNotIn("ended_at IS NULL", query)

    @patch("app.questlog_web.views_soulslike.capture_run_build_snapshot")
    @patch("app.questlog_web.views_soulslike._owned_journey_build_choices")
    def test_build_attachment_uses_owned_same_game_choices(
        self, owned_choices, capture_snapshot,
    ):
        db = MagicMock()
        source_result = MagicMock()
        source_result.mappings.return_value.first.return_value = {
            "id": 41,
            "game": "crimson_desert",
            "game_mode": "retail",
            "build_id": None,
        }
        db.execute.side_effect = [source_result, _rows_result([]), MagicMock()]
        owned_choices.return_value = [{"id": 12, "name": "Owned build"}]

        result = attach_owned_journey_build(
            db, user_id=7, token="Owned-Token", build_id=12,
        )

        self.assertTrue(result["ok"])
        owned_choices.assert_called_once_with(
            db, user_id=7, game="crimson_desert", game_mode="retail",
        )
        capture_snapshot.assert_called_once()
        update_params = db.execute.call_args_list[2].args[1]
        self.assertEqual(update_params["uid"], 7)
        self.assertEqual(update_params["build_id"], 12)

    @patch("app.questlog_web.views_soulslike.capture_run_build_snapshot")
    @patch("app.questlog_web.views_soulslike._owned_journey_build_choices")
    def test_build_attachment_rejects_build_connected_to_another_journey(
        self, owned_choices, capture_snapshot,
    ):
        db = MagicMock()
        source_result = MagicMock()
        source_result.mappings.return_value.first.return_value = {
            "id": 41,
            "game": "elden_ring",
            "game_mode": "err",
            "build_id": None,
        }
        db.execute.side_effect = [source_result, _rows_result([{
            "id": 42,
            "session_token": "Other-Journey-Token",
            "build_name": "NG run",
            "build_id": 12,
        }])]
        owned_choices.return_value = [{"id": 12, "name": "Owned build"}]

        result = attach_owned_journey_build(
            db, user_id=7, token="Owned-Token", build_id=12,
        )

        self.assertFalse(result["ok"])
        self.assertEqual(result["status"], 409)
        self.assertEqual(result["code"], "build_already_connected")
        self.assertEqual(result["journey_token"], "Other-Journey-Token")
        self.assertIn("new build", result["error"])
        capture_snapshot.assert_not_called()
        self.assertEqual(db.execute.call_count, 2)

    @patch("app.questlog_web.views_soulslike._owned_journey_build_choices")
    def test_build_attachment_rejects_unowned_or_cross_game_build(
        self, owned_choices,
    ):
        db = MagicMock()
        source_result = MagicMock()
        source_result.mappings.return_value.first.return_value = {
            "id": 41,
            "game": "crimson_desert",
            "game_mode": "retail",
            "build_id": None,
        }
        db.execute.return_value = source_result
        owned_choices.return_value = [{"id": 12, "name": "Owned build"}]

        result = attach_owned_journey_build(
            db, user_id=7, token="Owned-Token", build_id=99,
        )

        self.assertFalse(result["ok"])
        self.assertEqual(result["status"], 404)
        self.assertEqual(db.execute.call_count, 1)

    @patch("app.questlog_web.views_soulslike.get_db_session")
    def test_builder_journeys_are_owner_and_game_scoped(self, session_factory):
        db = MagicMock()
        result = MagicMock()
        result.mappings.return_value.all.return_value = [{
            "session_token": "Owned-Token-123",
            "build_name": "Crimson run",
            "build_id": None,
        }]
        db.execute.return_value = result
        session_factory.return_value = nullcontext(db)
        request = RequestFactory().get(
            "/soulslike/builder/?game=crimson_desert&journey=Owned-Token-123"
        )
        request.web_user = SimpleNamespace(id=7)

        context = builder_journey_context(request, "crimson_desert")

        self.assertEqual(context["selected_journey_token"], "Owned-Token-123")
        self.assertEqual(context["builder_journeys"][0]["name"], "Crimson run")
        self.assertFalse(context["builder_journeys"][0]["has_build"])
        self.assertEqual(context["builder_game_label"], "Crimson Desert")
        params = db.execute.call_args.args[1]
        self.assertEqual(params["uid"], 7)
        self.assertEqual(params["game"], "crimson_desert")
        self.assertEqual(params["game_mode"], "retail")
        query = str(db.execute.call_args.args[0])
        self.assertNotIn("build_id IS NULL", query)

    @patch("app.questlog_web.views_soulslike.get_db_session")
    def test_builder_does_not_offer_journey_that_already_has_a_build(
        self, session_factory,
    ):
        db = MagicMock()
        result = MagicMock()
        result.mappings.return_value.all.return_value = [{
            "session_token": "Owned-Token-123",
            "build_name": "Existing Journey",
            "build_id": 99,
        }]
        db.execute.return_value = result
        session_factory.return_value = nullcontext(db)
        request = RequestFactory().get("/soulslike/builder/?game=err")
        request.web_user = SimpleNamespace(id=7)

        context = builder_journey_context(request, "err")

        self.assertEqual(context["builder_journeys"], [])
        self.assertIsNone(context["connected_builder_journey"])

    @patch("app.questlog_web.views_soulslike.get_db_session")
    def test_dd2_builder_can_open_build_from_active_linked_journey(
        self, session_factory,
    ):
        db = MagicMock()
        result = MagicMock()
        result.mappings.return_value.all.return_value = [{
            "session_token": "DD2-Journey-123",
            "build_name": "Warfarer Journey",
            "build_id": 77,
            "ended_at": None,
            "is_archived": 0,
        }]
        db.execute.return_value = result
        session_factory.return_value = nullcontext(db)
        request = RequestFactory().get(
            "/soulslike/builder/?game=dragons_dogma_2"
        )
        request.web_user = SimpleNamespace(id=7)

        context = builder_journey_context(request, "dragons_dogma_2")

        self.assertEqual(context["builder_journeys"], [])
        self.assertEqual(
            context["builder_linked_journeys"][0]["name"],
            "Warfarer Journey",
        )
        self.assertIn(
            "build=77", context["builder_linked_journeys"][0]["url"],
        )

    @patch("app.questlog_web.views_soulslike.get_db_session")
    def test_loaded_owned_build_shows_its_connected_journey(
        self, session_factory,
    ):
        db = MagicMock()
        build_result = MagicMock()
        build_result.scalar.return_value = 99
        journey_result = _rows_result([{
            "session_token": "Connected-Journey-123",
            "build_name": "Flamelost Radahn",
            "build_id": 99,
            "ended_at": None,
            "is_archived": 0,
        }])
        db.execute.side_effect = [build_result, journey_result]
        session_factory.return_value = nullcontext(db)
        request = RequestFactory().get(
            "/soulslike/builder/?game=err&load=MlVgxXshnxZO2w"
        )
        request.web_user = SimpleNamespace(id=7)

        context = builder_journey_context(request, "err")

        self.assertEqual(context["builder_journeys"], [])
        self.assertEqual(
            context["connected_builder_journey"]["name"],
            "Flamelost Radahn",
        )
        self.assertTrue(context["connected_builder_journey"]["is_active"])
        self.assertEqual(
            context["connected_builder_journey"]["url"],
            "/soulslike/runs/Connected-Journey-123/",
        )
        lookup_params = db.execute.call_args_list[0].args[1]
        self.assertEqual(lookup_params["token"], "MlVgxXshnxZO2w")
        self.assertEqual(lookup_params["uid"], 7)

    def test_builder_connection_template_shows_one_connected_journey(self):
        source = BUILDER_CONNECTION_TEMPLATE.read_text()

        self.assertIn("connected_builder_journey", source)
        self.assertIn("Open Journey", source)
        self.assertIn("new build for a new Journey or NG+", source)
        self.assertNotIn("builder-journey-replace", source)
        self.assertIn("Continue an active Journey", source)

    @patch("app.questlog_web.views_soulslike.get_db_session")
    def test_builder_does_not_preselect_unreturned_token(self, session_factory):
        db = MagicMock()
        result = MagicMock()
        result.mappings.return_value.all.return_value = []
        db.execute.return_value = result
        session_factory.return_value = nullcontext(db)
        request = RequestFactory().get(
            "/soulslike/builder/?game=err&journey=Someone-Elses-Token"
        )
        request.web_user = SimpleNamespace(id=7)

        context = builder_journey_context(request, "err")

        self.assertEqual(context["selected_journey_token"], "")
        self.assertEqual(context["builder_journeys"], [])

    def test_builder_game_label_is_canonical_without_an_account(self):
        request = RequestFactory().get(
            "/soulslike/builder/?game=crimson_desert",
        )
        request.web_user = None

        context = builder_journey_context(request, "crimson_desert")

        self.assertEqual(context["builder_game_label"], "Crimson Desert")

    def test_schema_has_one_case_sensitive_source_binding_and_owner_index(self):
        self.assertIn("UNIQUE KEY uq_web_journey_state_source", DDL)
        self.assertIn("COLLATE utf8mb4_bin", DDL)
        self.assertIn("KEY idx_web_journey_state_owner", DDL)

    def test_plain_text_normalization_removes_controls_and_enforces_limit(self):
        self.assertEqual(normalize_plain_text("  Goal\x00\r\nnext  ", 20), "Goal\nnext")
        with self.assertRaises(ValueError):
            normalize_plain_text("1234", 3)

    def test_boolean_visibility_fields_are_strict(self):
        with self.assertRaises(ValueError):
            validate_state_payload({"share_current_goal": "false"})

    def test_public_state_never_returns_private_notes_or_unshared_fields(self):
        db = MagicMock()
        db.execute.return_value = _result({
            "current_goal": "Reach the capital",
            "next_action": "Upgrade weapon",
            "private_notes": "Secret route",
            "share_current_goal": 1,
            "share_next_action": 0,
            "updated_at": 10,
        })

        state = load_journey_state(
            db,
            source_type=SOURCE_SOULSLIKE,
            source_id="public-token",
            owner_user_id=7,
            is_owner=False,
        )

        self.assertEqual(state["current_goal"], "Reach the capital")
        self.assertIsNone(state["next_action"])
        self.assertIsNone(state["private_notes"])
        params = db.execute.call_args.args[1]
        self.assertEqual(params["owner_user_id"], 7)

    def test_public_plan_filters_each_queued_and_completed_objective(self):
        db = MagicMock()
        db.execute.side_effect = [
            _available_result(),
            _plan_columns_result(),
            _result({
                "current_goal": "Public current",
                "next_action": "Private next",
                "private_notes": "Never public",
                "share_current_goal": 1,
                "share_next_action": 0,
                "current_objective_type": "session",
                "next_objective_type": "goal",
                "objective_queue_json": json.dumps([
                    {"id": "public1", "title": "Public queue", "type": "goal", "is_public": True},
                    {"id": "private1", "title": "Private queue", "type": "challenge", "is_public": False},
                ]),
                "completed_objectives_json": json.dumps([
                    {"id": "done1", "title": "Public done", "type": "goal", "is_public": True, "completed_at": 10},
                    {"id": "done2", "title": "Private done", "type": "goal", "is_public": False, "completed_at": 11},
                ]),
                "updated_at": 12,
            }),
        ]

        state = load_journey_state(
            db,
            source_type=SOURCE_SOULSLIKE,
            source_id="public-token",
            owner_user_id=7,
            is_owner=False,
        )

        self.assertEqual(state["current_goal"], "Public current")
        self.assertIsNone(state["next_action"])
        self.assertEqual([item["title"] for item in state["quest_queue"]], ["Public queue"])
        self.assertEqual([item["title"] for item in state["completed_objectives"]], ["Public done"])
        self.assertIsNone(state["private_notes"])

    def test_owner_state_returns_private_fields(self):
        db = MagicMock()
        db.execute.return_value = _result({
            "current_goal": "Goal",
            "next_action": "Next",
            "private_notes": "Private",
            "share_current_goal": 0,
            "share_next_action": 0,
            "updated_at": 10,
        })

        state = load_journey_state(
            db,
            source_type=SOURCE_SOULSLIKE,
            source_id="owned-token",
            owner_user_id=7,
            is_owner=True,
        )

        self.assertEqual(state["private_notes"], "Private")

    def test_missing_schema_degrades_to_unavailable_empty_state(self):
        db = MagicMock()
        db.execute.side_effect = OperationalError("query", {}, Exception("missing"))

        state = load_journey_state(
            db,
            source_type=SOURCE_SOULSLIKE,
            source_id="owned-token",
            owner_user_id=7,
            is_owner=True,
        )

        self.assertFalse(state["available"])
        self.assertIsNone(state["private_notes"])

    def test_save_verifies_source_owner_before_insert(self):
        db = MagicMock()
        db.execute.return_value = _result(None)

        state = save_owned_soulslike_state(
            db, user_id=7, token="not-owned", payload={},
        )

        self.assertIsNone(state)
        self.assertEqual(db.execute.call_count, 1)
        self.assertEqual(db.execute.call_args.args[1]["user_id"], 7)

    def test_save_binds_normalized_state_to_existing_source(self):
        db = MagicMock()
        db.execute.side_effect = [_result({
            "id": 41, "game": "err", "session_token": "Owned-Token",
        }), _available_result(), _plan_columns_result(), MagicMock()]

        state = save_owned_soulslike_state(
            db,
            user_id=7,
            token="owned-token",
            payload={
                "current_goal": "  Beat Messmer ",
                "next_action": "Upgrade the greatsword",
                "private_notes": "Check the western path",
                "share_current_goal": True,
                "share_next_action": False,
                "ignored": "not stored",
            },
        )

        self.assertEqual(state["current_goal"], "Beat Messmer")
        params = db.execute.call_args_list[3].args[1]
        self.assertEqual(params["source_id"], "Owned-Token")
        self.assertEqual(params["source_type"], SOURCE_SOULSLIKE)
        self.assertEqual(params["game_key"], "err")
        self.assertNotIn("ignored", params)

    def test_add_objectives_fills_current_next_then_queue(self):
        row = {
            "current_goal": "Beat Messmer",
            "next_action": "Find the spear",
            "current_objective_type": "goal",
            "next_objective_type": "session",
            "objective_queue_json": None,
            "completed_objectives_json": None,
            "private_notes": "Private",
            "share_current_goal": 1,
            "share_next_action": 0,
        }
        db = MagicMock()
        db.execute.side_effect = [
            _result({"id": 41, "game": "err", "session_token": "Owned"}),
            _available_result(),
            _plan_columns_result(),
            MagicMock(),
            _result(row),
            MagicMock(),
        ]

        state = mutate_owned_soulslike_plan(
            db,
            user_id=7,
            token="owned",
            payload={
                "action": "add",
                "title": "Explore Rauh Ruins",
                "objective_type": "challenge",
                "is_public": True,
            },
        )

        self.assertEqual(state["current_goal"], "Beat Messmer")
        self.assertEqual(state["next_action"], "Find the spear")
        self.assertEqual(state["quest_queue"][0]["title"], "Explore Rauh Ruins")
        self.assertEqual(state["quest_queue"][0]["type"], "challenge")
        self.assertTrue(state["quest_queue"][0]["is_public"])

    def test_complete_current_promotes_next_and_queue(self):
        row = {
            "current_goal": "Beat Messmer",
            "next_action": "Find the spear",
            "current_objective_type": "goal",
            "next_objective_type": "session",
            "objective_queue_json": json.dumps([{
                "id": "queued1",
                "title": "Explore Rauh Ruins",
                "type": "challenge",
                "is_public": True,
            }]),
            "completed_objectives_json": None,
            "private_notes": None,
            "share_current_goal": 1,
            "share_next_action": 0,
        }
        db = MagicMock()
        db.execute.side_effect = [
            _result({"id": 41, "game": "err", "session_token": "Owned"}),
            _available_result(),
            _plan_columns_result(),
            MagicMock(),
            _result(row),
            MagicMock(),
        ]

        state = mutate_owned_soulslike_plan(
            db,
            user_id=7,
            token="owned",
            payload={"action": "complete_current"},
        )

        self.assertEqual(state["current_goal"], "Find the spear")
        self.assertEqual(state["current_objective_type"], "session")
        self.assertEqual(state["next_action"], "Explore Rauh Ruins")
        self.assertEqual(state["next_objective_type"], "challenge")
        self.assertEqual(state["quest_queue"], [])
        self.assertEqual(state["completed_objectives"][0]["title"], "Beat Messmer")
        self.assertTrue(state["completed_objectives"][0]["is_public"])

    def test_queue_action_does_not_replace_current_or_next(self):
        row = {
            "current_goal": None,
            "next_action": None,
            "current_objective_type": "goal",
            "next_objective_type": "goal",
            "objective_queue_json": None,
            "completed_objectives_json": None,
            "private_notes": None,
            "share_current_goal": 0,
            "share_next_action": 0,
        }
        db = MagicMock()
        db.execute.side_effect = [
            _result({"id": 41, "game": "dragons_dogma_2", "session_token": "Owned"}),
            _available_result(), _plan_columns_result(), MagicMock(),
            _result(row), MagicMock(),
        ]
        state = mutate_owned_soulslike_plan(
            db, user_id=7, token="owned", payload={
                "action": "queue", "title": "Collect Ferrystones",
                "objective_type": "goal", "is_public": False,
            },
        )
        self.assertIsNone(state["current_goal"])
        self.assertIsNone(state["next_action"])
        self.assertEqual(state["quest_queue"][0]["title"], "Collect Ferrystones")

    def test_complete_named_records_and_removes_queued_objective(self):
        row = {
            "current_goal": "Reach Vernworth",
            "next_action": None,
            "current_objective_type": "goal",
            "next_objective_type": "goal",
            "objective_queue_json": json.dumps([{
                "id": "queued1", "title": "Collect Ferrystones",
                "type": "goal", "is_public": False,
            }]),
            "completed_objectives_json": None,
            "private_notes": None,
            "share_current_goal": 0,
            "share_next_action": 0,
        }
        db = MagicMock()
        db.execute.side_effect = [
            _result({"id": 41, "game": "dragons_dogma_2", "session_token": "Owned"}),
            _available_result(), _plan_columns_result(), MagicMock(),
            _result(row), MagicMock(),
        ]
        state = mutate_owned_soulslike_plan(
            db, user_id=7, token="owned", payload={
                "action": "complete_named", "title": "Collect Ferrystones",
                "objective_type": "goal", "is_public": False,
            },
        )
        self.assertEqual(state["quest_queue"], [])
        self.assertEqual(
            state["completed_objectives"][0]["title"], "Collect Ferrystones",
        )

    def test_plan_mutation_rejects_non_owner_before_schema_or_write(self):
        db = MagicMock()
        db.execute.return_value = _result(None)

        state = mutate_owned_soulslike_plan(
            db,
            user_id=8,
            token="someone-elses",
            payload={"action": "complete_current"},
        )

        self.assertIsNone(state)
        self.assertEqual(db.execute.call_count, 1)

    def test_plan_mutation_rejects_unknown_action_and_type(self):
        db = MagicMock()
        with self.assertRaisesRegex(ValueError, "Unknown"):
            mutate_owned_soulslike_plan(
                db, user_id=7, token="owned", payload={"action": "erase"},
            )
        with self.assertRaisesRegex(ValueError, "Objective type"):
            validate_state_payload({"current_objective_type": "raid"})

    def test_schema_failure_on_write_is_explicit(self):
        db = MagicMock()
        db.execute.side_effect = [
            _result({
                "id": 41, "game": "err", "session_token": "owned-token",
            }),
            OperationalError("insert", {}, Exception("missing")),
        ]

        with self.assertRaises(JourneyStateUnavailable):
            save_owned_soulslike_state(
                db, user_id=7, token="owned-token", payload={},
            )

    def test_deleting_source_state_is_owner_scoped(self):
        db = MagicMock()
        delete_result = MagicMock(rowcount=1)
        db.execute.side_effect = [_available_result(), delete_result]

        deleted = delete_owned_journey_state(
            db,
            user_id=7,
            source_type=SOURCE_SOULSLIKE,
            source_id="Owned-Token",
        )

        self.assertTrue(deleted)
        params = db.execute.call_args_list[1].args[1]
        self.assertEqual(params, {
            "user_id": 7,
            "source_type": SOURCE_SOULSLIKE,
            "source_id": "Owned-Token",
        })


@override_settings(SECURE_SSL_REDIRECT=False)
class JourneyStateEndpointTests(SimpleTestCase):
    def setUp(self):
        super().setUp()
        hub_mode = patch(
            'app.questlog_web.hub_access.effective_access_mode',
            return_value='public',
        )
        hub_mode.start()
        self.addCleanup(hub_mode.stop)

    def _authenticated_post(self, path, payload):
        token = 'a' * 32
        self.client.cookies['csrftoken'] = token
        return self.client.post(
            path,
            data=json.dumps(payload),
            content_type='application/json',
            HTTP_X_CSRFTOKEN=token,
        )

    def test_route_is_registered(self):
        path = "/api/soulslike/session/example/journey-state/"
        match = resolve(path)
        self.assertEqual(match.url_name, "api_sl_journey_state")
        self.assertEqual(reverse(match.url_name, kwargs={"token": "example"}), path)

    def test_plan_route_is_registered(self):
        path = "/api/soulslike/session/example/journey-plan/"
        match = resolve(path)
        self.assertEqual(match.url_name, "api_sl_journey_plan")
        self.assertEqual(reverse(match.url_name, kwargs={"token": "example"}), path)

    def test_build_link_route_is_registered_and_requires_login(self):
        path = "/api/soulslike/session/example/build/"
        match = resolve(path)
        self.assertEqual(match.url_name, "api_sl_journey_link_build")
        response = self.client.post(
            path,
            data=json.dumps({"build_id": 10}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 401)

    def test_owner_planner_route_is_registered(self):
        path = "/soulslike/runs/example/planner/"
        match = resolve(path)
        self.assertEqual(match.url_name, "questlog_web_sl_journey_planner")
        self.assertEqual(reverse(match.url_name, kwargs={"token": "example"}), path)

    def test_planner_requires_login_and_preserves_return_path(self):
        response = self.client.get("/soulslike/runs/example/planner/")
        self.assertEqual(response.status_code, 302)
        destination = urlsplit(response.url)
        self.assertEqual(destination.path, "/login/")
        self.assertEqual(parse_qs(destination.query), {"next": ["/soulslike/runs/example/planner/"]})

    @patch("app.questlog_web.views_soulslike.render")
    @patch("app.questlog_web.views_soulslike.load_journey_state")
    @patch("app.questlog_web.views_soulslike.get_db_session")
    def test_planner_loads_only_an_owned_journey(
        self, session_factory, load_state, render_view,
    ):
        db = MagicMock()
        db.execute.return_value = _result({
            "id": 41,
            "user_id": 7,
            "build_name": "Owned Journey",
            "game": "elden_ring",
            "game_mode": "vanilla",
            "session_token": "Owned-Token",
        })
        session_factory.return_value = nullcontext(db)
        load_state.return_value = {"available": True}
        render_view.return_value = MagicMock(status_code=200)
        request = RequestFactory().get("/soulslike/runs/Owned-Token/planner/")
        request.web_user = SimpleNamespace(id=7)

        view = sl_journey_planner
        while hasattr(view, '__wrapped__'):
            view = view.__wrapped__
        response = view(request, "Owned-Token")

        self.assertEqual(response.status_code, 200)
        query_params = db.execute.call_args_list[0].args[1]
        self.assertEqual(query_params["user_id"], 7)
        self.assertEqual(query_params["token"], "Owned-Token")
        self.assertEqual(load_state.call_args.kwargs["owner_user_id"], 7)
        self.assertTrue(load_state.call_args.kwargs["is_owner"])
        self.assertEqual(
            render_view.call_args.args[1],
            "questlog_web/sl_journey_planner.html",
        )

    @patch("app.questlog_web.views_soulslike.get_db_session")
    def test_planner_returns_not_found_for_a_non_owned_token(
        self, session_factory,
    ):
        db = MagicMock()
        db.execute.return_value = _result(None)
        session_factory.return_value = nullcontext(db)
        request = RequestFactory().get("/soulslike/runs/not-owned/planner/")
        request.web_user = SimpleNamespace(id=8)

        with self.assertRaises(Http404):
            view = sl_journey_planner
            while hasattr(view, '__wrapped__'):
                view = view.__wrapped__
            view(request, "not-owned")

    @patch("app.questlog_web.views_soulslike.save_owned_soulslike_state")
    @patch("app.questlog_web.views_soulslike.get_db_session")
    def test_planner_post_saves_without_javascript(
        self, session_factory, save_state,
    ):
        db = MagicMock()
        db.execute.return_value = _result({
            "id": 41,
            "user_id": 7,
            "build_name": "Owned Journey",
            "game": "elden_ring",
            "game_mode": "err",
            "session_token": "Owned-Token",
            "build_id": 12,
        })
        session_factory.return_value = nullcontext(db)
        save_state.return_value = {"available": True}
        request = RequestFactory().post(
            "/soulslike/runs/Owned-Token/planner/",
            data={
                "planner_action": "save_state",
                "current_objective_type": "session",
                "current_goal": "Defeat the next boss",
                "next_objective_type": "goal",
                "next_action": "Finish the expansion",
                "share_current_goal": "on",
                "share_next_action": "on",
                "private_notes": "Owner-only note",
            },
        )
        request.web_user = SimpleNamespace(id=7)
        view = sl_journey_planner
        while hasattr(view, '__wrapped__'):
            view = view.__wrapped__

        response = view(request, "Owned-Token")

        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            response.url,
            "/soulslike/runs/Owned-Token/planner/?updated=1",
        )
        self.assertEqual(
            save_state.call_args.kwargs["payload"]["current_goal"],
            "Defeat the next boss",
        )
        self.assertTrue(
            save_state.call_args.kwargs["payload"]["share_current_goal"],
        )
        db.commit.assert_called_once()

    def test_write_requires_login(self):
        response = self.client.post(
            "/api/soulslike/session/example/journey-state/",
            data=json.dumps({}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 401)

    def test_plan_write_requires_login(self):
        response = self.client.post(
            "/api/soulslike/session/example/journey-plan/",
            data=json.dumps({"action": "complete_current"}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 401)

    @patch("app.questlog_web.helpers.get_web_user")
    def test_cookie_authenticated_write_requires_csrf(self, get_web_user):
        get_web_user.return_value = SimpleNamespace(id=7)
        client = Client(enforce_csrf_checks=True)
        response = client.post(
            "/api/soulslike/session/example/journey-state/",
            data=json.dumps({}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 403)

    @patch("app.questlog_web.helpers.get_web_user")
    def test_cookie_authenticated_plan_write_requires_csrf(self, get_web_user):
        get_web_user.return_value = SimpleNamespace(id=7)
        client = Client(enforce_csrf_checks=True)
        response = client.post(
            "/api/soulslike/session/example/journey-plan/",
            data=json.dumps({"action": "complete_current"}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 403)

    @patch("app.questlog_web.views_soulslike.mutate_owned_soulslike_plan")
    @patch("app.questlog_web.views_soulslike.get_db_session")
    @patch("app.questlog_web.helpers.get_web_user")
    def test_owner_can_advance_plan(self, get_web_user, session_factory, mutate_plan):
        get_web_user.return_value = SimpleNamespace(id=7)
        db = MagicMock()
        session_factory.return_value = nullcontext(db)
        mutate_plan.return_value = {
            "available": True,
            "current_goal": "Find the spear",
            "next_action": None,
            "quest_queue": [],
            "completed_objectives": [],
        }

        response = self._authenticated_post(
            "/api/soulslike/session/owned/journey-plan/",
            {"action": "complete_current"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["ok"])
        self.assertEqual(mutate_plan.call_args.kwargs["user_id"], 7)
        db.commit.assert_called_once()

    @patch("app.questlog_web.views_soulslike.mutate_owned_soulslike_plan", return_value=None)
    @patch("app.questlog_web.views_soulslike.get_db_session")
    @patch("app.questlog_web.helpers.get_web_user")
    def test_non_owner_plan_source_is_not_found(self, get_web_user, session_factory, _mutate):
        get_web_user.return_value = SimpleNamespace(id=8)
        db = MagicMock()
        session_factory.return_value = nullcontext(db)

        response = self._authenticated_post(
            "/api/soulslike/session/someone-elses/journey-plan/",
            {"action": "complete_current"},
        )

        self.assertEqual(response.status_code, 404)
        db.rollback.assert_called_once()

    @patch("app.questlog_web.views_soulslike.save_owned_soulslike_state")
    @patch("app.questlog_web.views_soulslike.get_db_session")
    @patch("app.questlog_web.helpers.get_web_user")
    def test_owner_can_save_state(self, get_web_user, session_factory, save_state):
        get_web_user.return_value = SimpleNamespace(id=7)
        db = MagicMock()
        session_factory.return_value = nullcontext(db)
        save_state.return_value = {
            "available": True,
            "current_goal": "Beat Messmer",
            "next_action": None,
            "private_notes": None,
            "share_current_goal": True,
            "share_next_action": False,
            "updated_at": 10,
        }

        response = self._authenticated_post(
            "/api/soulslike/session/owned/journey-state/",
            {"current_goal": "Beat Messmer"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["ok"])
        save_state.assert_called_once()
        self.assertEqual(save_state.call_args.kwargs["user_id"], 7)
        db.commit.assert_called_once()

    @patch("app.questlog_web.views_soulslike.save_owned_soulslike_state", return_value=None)
    @patch("app.questlog_web.views_soulslike.get_db_session")
    @patch("app.questlog_web.helpers.get_web_user")
    def test_non_owner_source_is_not_found(self, get_web_user, session_factory, _save):
        get_web_user.return_value = SimpleNamespace(id=8)
        db = MagicMock()
        session_factory.return_value = nullcontext(db)

        response = self._authenticated_post(
            "/api/soulslike/session/someone-elses/journey-state/",
            {},
        )

        self.assertEqual(response.status_code, 404)
        db.rollback.assert_called_once()

    def test_journey_is_compact_and_full_editor_lives_in_owner_planner(self):
        run_source = RUN_TEMPLATE.read_text(encoding="utf-8")
        planner_source = PLANNER_TEMPLATE.read_text(encoding="utf-8")

        self.assertNotIn('id="journey-state-form"', run_source)
        self.assertNotIn("journey_state.private_notes", run_source)
        self.assertNotIn("Quest Queue</h2>", run_source)
        self.assertIn("Current Objective", run_source)
        self.assertIn("Up Next", run_source)
        self.assertIn("Manage plan", run_source)
        self.assertIn("Mark complete", run_source)

        self.assertIn('id="journey-state-form"', planner_source)
        self.assertIn('method="post"', planner_source)
        self.assertIn('{% csrf_token %}', planner_source)
        self.assertIn('name="planner_action" value="save_state"', planner_source)
        self.assertIn('name="planner_action" value="add"', planner_source)
        self.assertIn("journey_state.private_notes", planner_source)
        self.assertIn("Private notes never appear", planner_source)
        self.assertIn("Quest Queue", planner_source)
        self.assertIn("data-plan-action=\"complete_current\"", planner_source)
        self.assertIn("journey-plan/", planner_source)
        self.assertIn("Recently completed", planner_source)
        self.assertNotIn("share_private_notes", planner_source)
        self.assertNotIn("|| !window.csrfFetch", planner_source)
        self.assertNotIn("|| !window.csrfFetch", run_source)
