"""Verify public game API error contracts with isolated request fixtures."""
from inspect import unwrap
from types import SimpleNamespace
from unittest.mock import patch

from django.test import RequestFactory, SimpleTestCase

from app.dragons_dogma_2 import views as dd2
from app.enshrouded import builds as enshrouded_builds
from app.enshrouded import views as enshrouded
from app.no_rest_for_the_wicked.views import api_nrftw_builder_calculate
from app.public_errors import PublicInputError


class GameApiPublicErrorTests(SimpleTestCase):
    def test_dd2_map_preserves_authored_bounds_error_and_defaults_bad_zoom(self):
        map_view = unwrap(dd2.api_dd2_map_placements)
        factory = RequestFactory()
        with patch.object(dd2, "active_release", return_value={"schema_version": "7r7"}):
            for values, message in (
                ({"x_min": 2, "x_max": 1, "zoom": 1}, "viewport bounds must increase"),
                ({"x_min": 1, "x_max": 2, "zoom": "bad"}, "Invalid map coordinates."),
            ):
                request = factory.get("/map/", {"y_min": 1, "y_max": 2, **values})
                response = map_view(request)
                self.assertEqual(response.status_code, 400)
                self.assertJSONEqual(response.content, {"error": message})

    def test_build_parser_failures_use_fixed_messages(self):
        for view, message in (
            (dd2.api_dd2_build_stats, "Invalid build request."),
            (api_nrftw_builder_calculate, "Invalid build payload."),
            (enshrouded.api_build_save, "Invalid build request."),
        ):
            with self.subTest(view=view.__name__):
                request = RequestFactory().post("/build/", "{", content_type="application/json")
                response = unwrap(view)(request)
                self.assertEqual(response.status_code, 400)
                self.assertJSONEqual(response.content, {"error": message})

    def test_enshrouded_build_keeps_authored_message_and_status(self):
        save = unwrap(enshrouded.api_build_save)
        request = RequestFactory().post("/build/", {}, content_type="application/json")
        request.web_user = SimpleNamespace(id=1)
        for failure, status, message in (
            (PublicInputError("Enter a build name."), 400, "Enter a build name."),
            (enshrouded_builds.BuildNotFound(), 404, "Build not found."),
            (enshrouded_builds.BuildLimitReached(), 409, "You have reached the 50-build limit."),
        ):
            with patch.object(enshrouded, "save_build", side_effect=failure):
                response = save(request)
            self.assertEqual(response.status_code, status)
            self.assertJSONEqual(response.content, {"error": message})

    def test_dd2_progress_keeps_journey_text_validation(self):
        from app.dragons_dogma_2.player import apply_player_record_action

        for field, maximum in (("purpose", 300), ("personal_note", 4000)):
            with self.subTest(field=field):
                with self.assertRaisesRegex(PublicInputError, f"Text must be {maximum} characters or fewer."):
                    apply_player_record_action(
                        None, user_id=1, game_id="dragons_dogma_2",
                        stable_id="fixture", label="Fixture",
                        payload={field: "a" * (maximum + 1)},
                    )
