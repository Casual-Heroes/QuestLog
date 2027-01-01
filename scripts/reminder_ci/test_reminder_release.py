"""Offline regression checks for reminder delivery, owner access and timing."""

from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit
from unittest.mock import patch

from bs4 import BeautifulSoup
from django.http import Http404
from django.template.loader import render_to_string
from app.alfador_ai import (
    reminder_announcements as announcements,
    test_reminders,
    reminders,
)
from django.test import SimpleTestCase
from django.urls import resolve

from app.alfador_ai import gmail_views, web_body
from app.alfador_ai.gmail_oauth import Grant, SCOPES
from app.alfador_ai import tests as support
from cryptography.fernet import Fernet
from secrets import token_urlsafe


def consent_query(html: str) -> dict[str, list[str]]:
    anchors = BeautifulSoup(html, "html.parser").select("main a[href]")
    links = [a["href"] for a in anchors if a.get_text(strip=True) == "Continue to Google"]
    if len(links) != 1:
        raise AssertionError("Expected exactly one Google consent link")
    link = links[0]
    if not link.isascii() or not link.isprintable() or link != link.strip():
        raise AssertionError("Invalid consent link")
    parsed = urlsplit(link)
    if (
        parsed.scheme != "https"
        or parsed.netloc != "accounts.google.com"
        or parsed.path != "/o/oauth2/v2/auth"
        or "#" in link
    ):
        raise AssertionError("Unexpected Google consent endpoint")
    return parse_qs(parsed.query)


class ReminderGmailTests(SimpleTestCase):
    callback_return = "/elric/settings/"
    db = support.AIContractTests.db
    request_data = support.AIContractTests.request_data
    pending = support.AIContractTests.pending
    approved = support.AIContractTests.approved

    def setUp(self):
        from django.test import override_settings

        self.enterContext(override_settings(ALLOWED_HOSTS=["testserver"]))
        support.AIContractTests.setUp(self)
        self.enterContext(
            patch.object(
                gmail_views, "cipher", return_value=Fernet(Fernet.generate_key())
            )
        )
        self.enterContext(
            patch(
                "httpx.HTTPTransport.handle_request",
                side_effect=AssertionError("External HTTP forbidden"),
            )
        )
        gmail_views.metadata.create_all(self.engine)
        self.enterContext(patch.object(gmail_views, "session", self.db))
        self.enterContext(
            patch.dict(
                "os.environ",
                {
                    "ALFADOR_WEB_OWNER_ID": "1",
                    "ALFADOR_GMAIL_CLIENT_ID": "synthetic-client",
                    "ALFADOR_GMAIL_CLIENT_SECRET": token_urlsafe(24),
                },
            )
        )
        self.owner = self.enterContext(
            patch.object(
                web_body,
                "get_web_user",
                return_value=SimpleNamespace(id=1, is_admin=True),
            )
        )
        self.exchange = self.enterContext(
            patch.object(
                gmail_views,
                "exchange",
                return_value=Grant(
                    "synthetic-user", "mail@example.invalid", "fixture-renewal"
                ),
            )
        )

    def attach(self, request, body="a" * 32):
        request.session = {"web_user_id": 1, "alfador_web_session": body}
        from django.middleware.csrf import get_token

        request.META["HTTP_ORIGIN"] = "https://testserver"
        request.META["HTTP_X_CSRFTOKEN"] = get_token(request)
        request.COOKIES["csrftoken"] = request.META["CSRF_COOKIE"]
        return request

    def manage(self, action, capability):
        req = self.attach(
            self.factory.post(
                "/elric/gmail/",
                {"action": action, "capability": capability},
                secure=True,
            )
        )
        return gmail_views.manage(req)

    def test_exact_google_consent_endpoint(self):
        def anchor(url):
            return f'<main><a href="{url}">Continue to Google</a></main>'

        url = "https://accounts.google.com/o/oauth2/v2/auth?state=demo&amp;scope=email"
        self.assertEqual(consent_query(anchor(url)), {"state": ["demo"], "scope": ["email"]})
        for other in (
            "accounts-google.com", "accounts.google-com", "accounts.google.com.invalid",
            "accounts.google.com@other.invalid", "accounts.google.com:444", "accounts.\tgoogle.com",
        ):
            with self.subTest(host=other), self.assertRaises(AssertionError):
                consent_query(anchor(url.replace("accounts.google.com", other)))
        for invalid in (url.replace("https:", "http:"), url.replace("/auth?", "/other?"), url + "#fragment"):
            with self.assertRaises(AssertionError):
                consent_query(anchor(invalid))
        with self.assertRaises(AssertionError):
            consent_query(anchor(url) * 2)

    def connect(self, capability):
        response = self.manage("connect", capability)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Referrer-Policy"], "no-referrer")
        query = consent_query(response.content.decode())
        self.assertEqual(query["redirect_uri"], [gmail_views.CALLBACK])
        self.assertEqual(query["scope"], ["openid email " + SCOPES[capability]])
        return query["state"][0]

    def callback(self, state, body="a" * 32):
        route = "/alfador/gmail/callback/"
        req = self.attach(
            self.factory.get(route, {"state": state, "code": "synthetic-code"}), body
        )
        return resolve(route).func(req)

    def legacy_send(self):
        self.assertEqual(self.manage("connect", "reminders").status_code, 400)
        with self.db() as db:
            db.execute(
                gmail_views.grants.insert().values(
                    owner_id=1,
                    capability="reminders",
                    subject="synthetic-user",
                    mailbox="mail@example.invalid",
                    connected_at=self.now,
                    credential=gmail_views.cipher().encrypt(b"legacy-test").decode(),
                )
            )

    def send_mailbox(self):
        with self.db() as db:
            table = gmail_views.grants
            return (
                db.execute(table.select().where(gmail_views.key(table, 1, "reminders")))
                .mappings()
                .one()["mailbox"]
            )

    def test_exact_callback_owner_browser_and_single_use(self):
        state = self.connect("read")
        self.assertIn("gmail=expired", self.callback(state, "b" * 32)["Location"])
        self.exchange.assert_not_called()
        self.assertEqual(self.callback(state)["Location"], self.callback_return)
        self.assertIn("gmail=expired", self.callback(state)["Location"])
        self.exchange.assert_called_once()
        rows = gmail_views.panel(1)
        self.assertEqual(rows[0]["mailbox"], "mail@example.invalid")
        self.assertEqual([r["id"] for r in rows], ["read"])
        with self.db() as db:
            saved = (
                db.execute(gmail_views.grants.select()).mappings().one()["credential"]
            )
            self.assertNotIn("fixture-renewal", saved)
            self.assertEqual(
                gmail_views.cipher().decrypt(saved.encode()), b"fixture-renewal"
            )

    def test_independent_disconnect_and_same_mailbox(self):
        self.legacy_send()
        self.exchange.return_value = Grant(
            "other-user", "other@example.invalid", "fixture-renewal"
        )
        self.assertIn("gmail=account", self.callback(self.connect("read"))["Location"])
        self.exchange.return_value = Grant(
            "synthetic-user", "mail@example.invalid", "fixture-renewal"
        )
        self.callback(self.connect("read"))
        self.assertEqual(gmail_views.panel(1)[0]["mailbox"], self.send_mailbox())
        self.manage("disconnect", "read")
        self.assertEqual([x["mailbox"] for x in gmail_views.panel(1)], [None])
        self.owner.return_value = SimpleNamespace(id=2, is_admin=True)
        with self.assertRaises(Http404):
            self.manage("disconnect", "reminders")
        self.assertEqual(self.send_mailbox(), "mail@example.invalid")

    def test_sends_one_due_reminder_only_to_verified_mailbox(self):
        from email import policy
        from email.parser import BytesParser
        from base64 import urlsafe_b64decode
        from app.alfador_ai import gmail_delivery, reminders

        gmail_views.metadata.create_all(self.engine)
        reminders.metadata.create_all(self.engine)
        self.legacy_send()
        with self.db() as db:
            db.execute(
                reminders.records.insert().values(
                    id="a" * 32,
                    owner_id=1,
                    label="Check the release",
                    due_at=self.now + 60,
                    time_zone="UTC",
                    deduplication="a" * 64,
                )
            )

        def google(client, method, url, **kwargs):
            if url == gmail_delivery.GOOGLE_TOKEN_ENDPOINT:
                return {"access_token": "synthetic-access"}
            self.assertEqual(method, "POST")
            self.assertTrue(url.endswith("/messages/send"))
            message = BytesParser(policy=policy.default).parsebytes(
                urlsafe_b64decode(kwargs["json"]["raw"])
            )
            self.assertEqual(str(message["To"]), "mail@example.invalid")
            self.assertIsNone(message["Cc"])
            self.assertIsNone(message["Bcc"])
            self.assertEqual(message.get_all("To"), ["mail@example.invalid"])
            return {"id": "synthetic-delivery"}

        with (
            patch.object(gmail_delivery, "session", self.db),
            patch.object(gmail_delivery, "google_json", side_effect=google) as request,
        ):
            self.assertFalse(gmail_delivery.send_due(2, self.now + 60))
            request.assert_not_called()
            self.assertFalse(gmail_delivery.send_due(1, self.now + 59))
            self.assertTrue(gmail_delivery.send_due(1, self.now + 60))
            self.assertFalse(gmail_delivery.send_due(1, self.now + 61))
        self.assertEqual(request.call_count, 2)

    def test_current_owner_can_search_but_send_grant_cannot_read(self):
        from app.alfador_ai import gmail_delivery
        from app.alfador_ai.test_reminders import ReminderTests

        post = ReminderTests.post.__get__(self)
        self.machine = token_urlsafe(48)
        self.enterContext(
            patch.dict(
                "os.environ",
                {
                    "ALFADOR_REMINDERS_ENABLED": "true",
                    "ALFADOR_REMINDERS_CORE_TOKEN": self.machine,
                },
            )
        )
        from app.alfador_ai import reminders

        self.enterContext(patch.object(reminders, "session", self.db))
        self.desktop, _ = support.AIContractTests.issued(self, observation=False)
        self.other, _ = support.AIContractTests.issued(self, observation=False, owner=2)
        gmail_views.metadata.create_all(self.engine)
        self.legacy_send()
        args = {"query": "release"}
        with patch.object(gmail_delivery, "google_json") as request:
            self.assertEqual(
                post("gmail_find", args)[1]["gmail_status"], "disconnected"
            )
            self.assertEqual(post("gmail_find", args, self.other)[0], 403)
            request.assert_not_called()

        self.callback(self.connect("read"))
        responses = [
            {"access_token": "synthetic-access"},
            {"messages": [{"id": "synthetic-item"}]},
            {
                "id": "synthetic-item",
                "snippet": "Draft is ready",
                "payload": {"headers": [{"name": "Subject", "value": "Release notes"}]},
            },
        ]
        with patch.object(
            gmail_delivery, "google_json", side_effect=responses
        ) as request:
            self.assertEqual(post("gmail_find", args, self.other)[0], 403)
            request.assert_not_called()
            status, payload = post("gmail_find", args)
        self.assertEqual(status, 200)
        self.assertEqual(
            payload["messages"],
            [{"subject": "Release notes", "snippet": "Draft is ready"}],
        )
        self.assertEqual(
            [item.args[1] for item in request.call_args_list], ["POST", "GET", "GET"]
        )
        params = request.call_args.kwargs["params"]
        self.assertEqual(params["fields"], "id,snippet,payload(headers(name,value))")


class AdvanceReminderTests(SimpleTestCase):
    setUp = test_reminders.ReminderTests.setUp
    db = test_reminders.ReminderTests.db
    request_data = test_reminders.ReminderTests.request_data
    pending = test_reminders.ReminderTests.pending
    approved = test_reminders.ReminderTests.approved
    issued = test_reminders.ReminderTests.issued
    post = test_reminders.ReminderTests.post

    def test_panel_form_and_secure_owner_save(self):
        announcements.metadata.create_all(self.engine)
        panel = render_to_string(
            "alfador_ai/settings.html",
            {"alfador_reminders": reminders.browser_panel(1)},
        )
        self.assertIn('name="lead_minutes"', panel)
        self.assertIn('value="15"', panel)
        disabled = render_to_string(
            "alfador_ai/settings.html", {"alfador_reminders": {"unavailable": True}}
        )
        self.assertNotIn('name="lead_minutes"', disabled)
        with (
            patch.object(web_body, "get_web_user") as user,
            patch.object(web_body, "database_session", self.db),
        ):
            route = "/elric/reminders/timing/"
            user.return_value = SimpleNamespace(id=1, is_admin=True)
            request = self.factory.post(
                route,
                "lead_minutes=25",
                content_type="application/x-www-form-urlencoded",
                secure=True,
            )
            request.session = {"web_user_id": 1}
            from django.middleware.csrf import get_token
            from django.test import override_settings

            self.enterContext(
                override_settings(
                    ALLOWED_HOSTS=["testserver"],
                    CSRF_FAILURE_VIEW="django.views.csrf.csrf_failure",
                )
            )
            request.META["HTTP_ORIGIN"] = "https://testserver"
            self.assertEqual(web_body.reminder_timing(request).status_code, 403)
            self.assertEqual(reminders.browser_panel(1)["lead_minutes"], 15)
            request.META["HTTP_X_CSRFTOKEN"] = get_token(request)
            request.COOKIES["csrftoken"] = request.META["CSRF_COOKIE"]
            response = web_body.reminder_timing(request)
            self.assertEqual(response.status_code, 302)
            self.assertEqual(reminders.browser_panel(1)["lead_minutes"], 25)
            user.return_value = SimpleNamespace(id=2, is_admin=True)
            with self.assertRaises(Http404):
                web_body.reminder_timing(request)
            self.assertEqual(reminders.browser_panel(1)["lead_minutes"], 25)
