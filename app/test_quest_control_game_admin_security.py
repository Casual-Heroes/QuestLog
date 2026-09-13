import json
from types import SimpleNamespace
from unittest import mock

from django.test import RequestFactory, SimpleTestCase


class GameAdminRequestSecurityTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.admin = SimpleNamespace(
            id=7,
            is_admin=True,
            is_mod=True,
            is_banned=False,
        )

    @mock.patch("app.questlog_web.views_admin.get_web_user")
    def test_requires_json_content_type(self, get_web_user):
        from app.questlog_web.views_admin import api_quest_control_god_action

        get_web_user.return_value = self.admin
        request = self.factory.post(
            "/api/admin/quest-control/god-action/",
            data="bot=VRising-VQuest01&action=broadcast",
            content_type="application/x-www-form-urlencoded",
        )

        response = api_quest_control_god_action(request)

        self.assertEqual(response.status_code, 415)

    @mock.patch("app.questlog_web.views_admin.get_web_user")
    def test_rejects_non_object_json(self, get_web_user):
        from app.questlog_web.views_admin import api_quest_control_god_action

        get_web_user.return_value = self.admin
        request = self.factory.post(
            "/api/admin/quest-control/god-action/",
            data=json.dumps(["broadcast"]),
            content_type="application/json",
        )

        response = api_quest_control_god_action(request)

        self.assertEqual(response.status_code, 400)

    @mock.patch("app.questlog_web.views_admin.get_web_user", return_value=None)
    def test_requires_authenticated_quest_control_role(self, _get_web_user):
        from app.questlog_web.views_admin import api_quest_control_god_action

        request = self.factory.post(
            "/api/admin/quest-control/god-action/",
            data=json.dumps({
                "bot": "VRising-VQuest01",
                "action": "broadcast",
                "message": "hello",
            }),
            content_type="application/json",
        )

        response = api_quest_control_god_action(request)

        self.assertEqual(response.status_code, 401)
