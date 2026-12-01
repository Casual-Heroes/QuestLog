"""Source-review test run alongside Core's synthetic AI acceptance fixtures."""
import asyncio
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from aiohttp.test_utils import TestClient, TestServer

from alphador_core.ai_acceptance import CONVERSATION
from alphador_core.assistant_modules.web_body import Gateway
from alphador_core.conversation import ConversationDecision
from alphador_core.conversation_history import ConversationHistory
from alphador_core.protocol import make_event
import test_ai_acceptance as acceptance


class CoreRelayRoundTrip(unittest.IsolatedAsyncioTestCase):
    async def test_desktop_and_android_relay_use_one_verified_subject(self):
        fixture = acceptance.EndpointTests()
        await fixture.asyncSetUp()
        self.addAsyncCleanup(fixture.asyncTearDown)
        location = self.enterContext(tempfile.TemporaryDirectory())
        fixture.service.history = ConversationHistory(Path(location) / "history.sqlite3")
        fixture.service.history_subject = "x" * 32
        phone_session = "4" * 32
        phone_device = "questlog-web-7-" + phone_session
        phone_token = "t" * 43

        async def introspect(token, device):
            grant = acceptance.claims(token, device)
            grant["subject_id"] = "x" * 32
            if token == phone_token:
                grant["scopes"] = [CONVERSATION]
            return grant

        original = fixture.service.controller_factory

        def controller_factory(directory):
            controller = original(directory)
            controller.on_transcript = type(controller).on_transcript.__get__(controller)
            controller.synthesize_reply = mock.AsyncMock(return_value=None)
            return controller

        fixture.service.introspect = introspect
        fixture.service.controller_factory = controller_factory
        key = "r" * 32
        headers = {
            "Authorization": "Bearer " + key, "X-Alfador-Web-Owner": "7",
            "X-Alfador-Web-Session": phone_session,
        }
        gateway = Gateway(owner="7", service_token=key,
                          core_origin=fixture.origin, core_history=True)
        async with TestClient(TestServer(gateway.app())) as browser:
            desktop, session, connection = await fixture.connect()
            try:
                with mock.patch("cc_controller_service.plan_conversation_sync", return_value=
                                ConversationDecision("answer", text="Saved from Core.")):
                    await desktop.send_json(make_event(
                        "text.submit", {"text": "Can you read this from Desktop?"},
                        device_id="device-a", session_id=session, event_id="b" * 32,
                    ))
                    for _ in range(15):
                        event = (await desktop.receive_json(timeout=3))["payload"]
                        if event.get("type") == "companion_response":
                            desktop_reply = event["history_id"]
                            break
                    else:
                        self.fail("Desktop reply did not arrive")

                    async with browser.post("/v1/web-body/session", headers=headers, json={
                        "device_id": phone_device, "access_token": phone_token,
                        "expires_at": int(time.time()) + 300,
                    }) as response:
                        self.assertEqual(response.status, 200, await response.text())
                    async with browser.get("/v1/web-body/history", headers=headers) as response:
                        self.assertEqual(response.status, 200)
                        phone_history = (await response.json())["messages"]
                    self.assertEqual(phone_history[-1], {
                        "id": desktop_reply, "role": "assistant", "text": "Saved from Core.",
                    })
                    async with browser.post("/v1/web-body/input", headers=headers, json={
                        "type": "text", "text": "Read this from Android. " + "Test. " * 103,
                    }) as response:
                        self.assertEqual(response.status, 200)
                        self.assertIn("input_event_id", await response.json())
                    for _ in range(40):
                        async with fixture.client.get(
                            fixture.origin + "/v1/ai/history", headers=fixture.headers(connection=connection),
                        ) as response:
                            self.assertEqual(response.status, 200)
                            desktop_history = (await response.json())["messages"]
                        if len(desktop_history) == 4:
                            break
                        await asyncio.sleep(0.025)
                    self.assertEqual([row["role"] for row in desktop_history],
                                     ["user", "assistant", "user", "assistant"])
                    self.assertTrue(desktop_history[2]["text"].startswith("Read this from Android."))
                    self.assertEqual(desktop_history[-1]["text"], "Saved from Core.")
            finally:
                await desktop.close()
