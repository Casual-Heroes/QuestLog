"""Verify public CreatorOS, LearningOS, and Highlight Hunter response messages."""
from unittest.mock import patch

from django.test import RequestFactory, SimpleTestCase

from app.creator_os import views as creator
from app.highlight_hunter import views as highlights
from app.learning_os import views as learning
from app.public_errors import PublicInputError, PublicPermissionError


class CreatorPublicErrorTests(SimpleTestCase):
    def test_authored_messages_and_statuses_are_preserved(self):
        for view in (creator, learning):
            with self.subTest(view=view.__name__):
                response = view._error(PublicPermissionError("That item is not available."))
                self.assertEqual(response.status_code, 403)
                self.assertJSONEqual(response.content, {"ok": False, "error": "That item is not available."})
                response = view._error(PublicInputError("Choose a name."))
                self.assertEqual(response.status_code, 400)
                self.assertJSONEqual(response.content, {"ok": False, "error": "Choose a name."})

    def test_unexpected_exceptions_are_replaced_by_fixed_messages(self):
        for view, label in ((creator, "CreatorOS"), (learning, "LearningOS")):
            with self.subTest(view=view.__name__):
                response = view._error(ValueError("Private diagnostics"))
                self.assertEqual(response.status_code, 400)
                self.assertJSONEqual(response.content, {"ok": False, "error": f"Invalid {label} request."})

    def test_highlight_feed_preserves_authored_limit_error(self):
        from inspect import unwrap
        request = RequestFactory().get("/highlights/", {"limit": "bad"})
        view = unwrap(highlights.api_public_creator_highlights)
        response = view(request, "fixture")
        self.assertEqual(response.status_code, 400)
        self.assertJSONEqual(response.content, {"error": "limit is invalid."})
        with patch.object(highlights, "_bounded_int", side_effect=ValueError("Private diagnostics")):
            response = view(request, "fixture")
        self.assertEqual(response.status_code, 400)
        self.assertJSONEqual(response.content, {"error": "Invalid Highlight Hunter limit or cursor."})

    def test_clip_reel_preserves_its_authored_selection_error(self):
        from app.creator_os.clip_reel import save_clip_reel_settings

        with self.assertRaises(PublicInputError) as failure:
            save_clip_reel_settings(None, 1, {"source_mode": "unsupported"})
        response = creator._error(failure.exception)
        self.assertJSONEqual(response.content, {"ok": False, "error": "Choose Twitch, YouTube Shorts, or both."})

    def test_host_apps_preserve_the_active_focus_cycle_error(self):
        from unittest.mock import MagicMock
        from app.questlog_web.focus_cycles import create_focus_cycle

        db = MagicMock()
        db.execute.return_value.scalar.return_value = 1
        with patch("app.questlog_web.focus_cycles.cycle_schema_available", return_value=True):
            for view, domain in ((creator, "creator"), (learning, "learning")):
                with self.subTest(domain=domain):
                    with self.assertRaises(PublicInputError) as failure:
                        create_focus_cycle(db, 1, {}, domain=domain)
                    response = view._error(failure.exception)
                    self.assertEqual(response.status_code, 400)
                    self.assertJSONEqual(response.content, {
                        "ok": False,
                        "error": "Finish or stop the active focus cycle before starting another.",
                    })
