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
