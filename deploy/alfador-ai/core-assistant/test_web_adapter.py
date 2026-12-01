import asyncio
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
import wave

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from alphador_core.assistant_modules.web_body import Gateway, CORE_HISTORY, HISTORY_RECEIPT, HISTORY_CURSOR
from alphador_core.assistant_modules.web_history import WebHistory


class WebAdapterTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.calls = []
        self.turn_inputs = []
        self.core_transcript = []
        self.advertise_history = False
        self.device = "questlog-web-7-" + "4" * 32
        self.turn = "1" * 32
        self.actor = "2" * 32
        self.reply = "3" * 32
        self.mic_reply = "5" * 32
        audio_bytes = BytesIO()
        with wave.open(audio_bytes, "wb") as wav:
            wav.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
            wav.writeframes(b"\x00\x00" * 1600)
        self.wave = audio_bytes.getvalue()
        self.service_credential = "f" * 32
        self.headers = {
            "Authorization": "Bearer " + self.service_credential,
            "X-Alfador-Web-Owner": "7", "X-Alfador-Web-Session": "4" * 32,
        }
        core = web.Application()
        core.add_routes([
            web.get("/v1/ai/ws", self.ws),
            web.post("/v1/ai/connection/renew", self.renew),
            web.post("/v1/ai/stt", self.stt),
            web.get("/v1/ai/audio/{name}", self.audio),
            web.get("/v1/ai/history", self.core_history),
        ])
        server = TestServer(core)
        await server.start_server()
        self.addAsyncCleanup(server.close)
        storage = self.enterContext(TemporaryDirectory())
        self.history_path = Path(storage) / "history.sqlite3"
        self.core_origin = str(server.make_url("/"))
        self.adapter = Gateway(owner="7", service_token=self.service_credential,
                               core_origin=self.core_origin, history_path=self.history_path)
        self.credential = {"device_id": self.device, "access_token": "t" * 43,
                           "expires_at": int(time.time()) + 600}
        self.client = TestClient(TestServer(self.adapter.app()))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)

    async def ws(self, request):
        device = request.headers["X-Alfador-Device"]
        self.assertRegex(device, r"^questlog-web-7-[a-f0-9]{32}$")
        socket = web.WebSocketResponse()
        await socket.prepare(request)
        await socket.send_json({
            "type": "core.hello", "session_id": self.turn,
            "payload": {"mode": "WAKE_ONLY", "is_muted": False, "device_id": device,
                        "authorization_renewal": {"epoch": 0},
                        "ai_connection": {"connection_id": self.actor,
                                    "authorization": "server_a_verified"},
                        **({"conversation_history": {
                            "schema": CORE_HISTORY, "path": "/v1/ai/history",
                            "receipt_type": HISTORY_RECEIPT, "cursor_header": HISTORY_CURSOR,
                            "page_size": 20,
                        }} if self.advertise_history else {})},
        })
        async for message in socket:
            event = message.json()
            self.calls.append(event["type"])
            self.assertEqual(event["session_id"], self.turn)
            if event["type"] in ("text.submit", "utterance.final"):
                text = event["payload"]["text"]
                self.turn_inputs.append(text)
                reply_id = self.mic_reply if text == "Spoken question" else self.reply
                spoken = event["type"] == "utterance.final"
                audio = f"/v1/ai/audio/{reply_id}.wav" if spoken else None
                if self.advertise_history:
                    key = len(self.core_transcript) + 1
                    self.core_transcript.extend([
                        {"id": key, "role": "user", "text": text},
                        {"id": key + 1, "role": "assistant", "text": "Core says hello."},
                    ])
                    await socket.send_json({
                        "type": "core.event", "session_id": self.turn,
                        "payload": {"type": HISTORY_RECEIPT, "input_event_id": event["event_id"],
                                    "history_id": key},
                    })
                await socket.send_json({
                    "type": "core.event", "session_id": self.turn,
                    "payload": {"type": "companion_response", "text": "Core says hello.",
                                "response_id": reply_id, "audio_url": audio,
                                "audio_status": "ready" if spoken else "text_only",
                                **({"history_id": key + 1} if self.advertise_history else {})},
                })
        return socket

    async def core_history(self, request):
        self.assertEqual(request.headers["X-Alfador-AI-Connection"], self.actor)
        self.assertEqual(request.headers["X-Alfador-Device"], self.device)
        self.assertEqual(request.headers["Authorization"], "Bearer " + self.credential["access_token"])
        before = int(request.headers.get(HISTORY_CURSOR, "100"))
        return web.json_response({"schema": CORE_HISTORY, "next_before": None,
                                  "messages": [row for row in self.core_transcript if row["id"] < before]})

    async def renew(self, request):
        self.assertEqual(request.headers["X-Alfador-AI-Connection"], self.actor)
        self.assertEqual(request.headers["Authorization"], "Bearer " + self.credential["access_token"])
        value = await request.json()
        self.assertEqual(value["expected_epoch"], 0)
        self.assertEqual(value["access_token"], self.replacement["access_token"])
        return web.json_response({
            "schema": "alfador.ai-renewal-receipt.v1", "request_id": value["request_id"],
            "connection_id": self.actor, "epoch": 1, "state_preserved": True,
            "connection": {"expires_at": self.replacement["expires_at"]},
        })

    async def stt(self, request):
        self.assertEqual(request.headers["X-Alfador-AI-Connection"], self.actor)
        field = await (await request.multipart()).next()
        self.assertEqual(field.name, "audio")
        self.assertEqual(await field.read(), b"recording fixture")
        return web.json_response({"text": "Spoken question"})

    async def audio(self, request):
        self.assertEqual(request.headers["X-Alfador-AI-Connection"], self.actor)
        self.assertIn(request.match_info["name"], {self.reply + ".wav", self.mic_reply + ".wav"})
        return web.Response(body=self.wave, content_type="audio/x-wav")

    async def post(self, path, **options):
        if path == "session":
            options["json"] = self.credential
        async with self.client.post("/v1/web-body/" + path, headers=self.headers, **options) as result:
            self.assertEqual(result.status, 200)
            return await result.json()

    async def poll(self, count):
        for _ in range(30):
            async with self.client.get("/v1/web-body/events", headers=self.headers) as result:
                events = (await result.json())["events"]
                if len(events) >= count:
                    return events
            await asyncio.sleep(.01)
        self.fail("Timed out waiting for Core events")

    async def test_text_recording_and_scoped_wave_playback(self):
        self.assertTrue((await self.post("session"))["ready"])
        await self.post("input", json={"type": "text", "text": "Typed question"})
        events = await self.poll(1)
        self.assertEqual(events[0]["text"], "Core says hello.")
        self.assertEqual(events[0]["response_id"], self.reply)
        async with self.client.get("/v1/web-body/audio/" + self.reply, headers=self.headers) as result:
            self.assertEqual(result.content_type, "audio/wav")
            self.assertEqual(await result.read(), self.wave)
        await self.post("input", json={"type": "speech.started"})
        await self.post("input", json={"type": "speech.ended"})
        headers = {**self.headers, "Content-Type": "audio/webm"}
        async with self.client.post("/v1/web-body/input", data=b"recording fixture", headers=headers) as result:
            self.assertEqual(result.status, 200)
        events = await self.poll(3)
        self.assertEqual([event["type"] for event in events], ["reply", "transcript", "reply"])
        self.assertEqual(events[-1]["response_id"], self.mic_reply)
        path = "/v1/web-body/audio/" + self.mic_reply
        async with self.client.get(path, headers=self.headers) as result:
            self.assertEqual(await result.read(), self.wave)
        await self.post("input", json={"type": "playback.completed", "response_id": self.mic_reply})
        async with self.client.get(path, headers=self.headers) as result:
            self.assertEqual(result.status, 404)
        self.assertEqual(self.calls[:5],
                         ["mode.set", "utterance.final", "speech.started", "speech.ended", "utterance.final"])
        long_prompt = "a" * 601
        await self.post("input", json={"type": "text", "text": long_prompt})
        events = await self.poll(4)
        self.assertEqual(self.turn_inputs[-1], long_prompt)
        self.assertEqual(events[-1]["audio_status"], "text_only")
        self.assertNotIn("response_id", events[-1])

    async def test_rejects_other_identity_and_unknown_audio(self):
        async with self.client.post("/v1/web-body/session", headers={**self.headers, "X-Alfador-Web-Owner": "8"}) as result:
            self.assertEqual(result.status, 404)
        await self.post("session")
        other_session = {**self.headers, "X-Alfador-Web-Session": "a" * 32}
        async with self.client.get("/v1/web-body/events", headers=other_session) as result:
            self.assertEqual(result.status, 409)
            self.assertEqual((await result.json())["code"], "web_session_in_use")
        async with self.client.get("/v1/web-body/audio/" + self.reply, headers=self.headers) as result:
            self.assertEqual(result.status, 404)
        wrong = {**self.credential, "device_id": "different-browser"}
        async with self.client.post("/v1/web-body/session", headers=self.headers, json=wrong) as result:
            self.assertEqual(result.status, 400)

    async def test_explicit_phone_switch_releases_old_web_socket(self):
        await self.post("session")
        old = self.adapter.body.ws
        phone_session = "a" * 32
        phone_headers = {**self.headers, "X-Alfador-Web-Session": phone_session}
        phone = {**self.credential, "device_id": "questlog-web-7-" + phone_session}
        async with self.client.post("/v1/web-body/session", headers=phone_headers, json=phone) as result:
            self.assertEqual(result.status, 409)
        self.assertFalse(old.closed)
        async with self.client.post(
            "/v1/web-body/session", headers=phone_headers, json={**phone, "takeover": True},
        ) as result:
            self.assertEqual(result.status, 200)
            self.assertTrue((await result.json())["ready"])
        self.assertTrue(old.closed)
        async with self.client.get("/v1/web-body/events", headers=self.headers) as result:
            self.assertEqual(result.status, 409)
        async with self.client.get("/v1/web-body/events", headers=phone_headers) as result:
            self.assertEqual(result.status, 200)
            self.assertEqual((await result.json())["events"], [])

    async def test_renewal_preserves_the_same_core_socket_and_cursor(self):
        await self.post("session")
        body = self.adapter.body
        socket = body.ws
        cursor = body.cursor
        body.expires_at = int(time.time()) + 80
        self.replacement = {**self.credential, "access_token": "u" * 43}
        async with self.client.post("/v1/web-body/session", headers=self.headers, json=self.replacement) as response:
            self.assertEqual(response.status, 200)
            self.assertGreater((await response.json())["renew_in"], 300)
        self.assertIs(self.adapter.body.ws, socket)
        self.assertEqual(body.cursor, cursor)
        self.assertEqual(body.epoch, 1)
        self.assertEqual(body.core_headers["Authorization"], "Bearer " + self.replacement["access_token"])

    async def test_history_follows_owner_across_browsers_and_relay_restart(self):
        connected = await self.post("session")
        typed = await self.post("input", json={"type": "text", "text": "Typed question"})
        events = await self.poll(1)
        self.assertGreater(events[0]["cursor"], connected["event_cursor"])
        phone = {**self.headers, "X-Alfador-Web-Session": "a" * 32}
        route = "/v1/web-body/history"
        async with self.client.get(route, headers=phone) as response:
            self.assertEqual(response.status, 200)
            self.assertIn("no-store", response.headers["Cache-Control"])
            history = (await response.json())["messages"]
        self.assertEqual(history, [
            {"id": typed["message_id"], "role": "user", "text": "Typed question"},
            {"id": events[0]["message_id"], "role": "assistant", "text": "Core says hello."},
        ])
        async with self.client.get(route, headers={**phone, "X-Alfador-Web-Owner": "8"}) as response:
            self.assertEqual(response.status, 404)
        await self.client.close()
        restored = Gateway(owner="7", service_token=self.service_credential,
                           core_origin=self.core_origin, history_path=self.history_path)
        async with TestClient(TestServer(restored.app())) as client:
            async with client.get(route, headers=phone) as response:
                self.assertEqual((await response.json())["messages"], history)

    def test_history_pages_without_crossing_owner_boundary(self):
        history = self.adapter.history
        alternate = WebHistory(self.history_path, "8")
        for key in range(21):
            history.append("user", str(key))
            alternate.append("assistant", "other owner")
        recent, before = history.page(2**53)
        self.assertEqual([row["text"] for row in recent], [str(key) for key in range(1, 21)])
        older, done = history.page(before)
        self.assertEqual([row["text"] for row in older], ["0"])
        self.assertIsNone(done)

    async def test_core_history_converges_with_web_ids_and_no_relay_writer(self):
        self.adapter.core_history = True
        self.adapter.history = None
        self.advertise_history = True
        self.core_transcript.append({"id": 1, "role": "assistant", "text": "From Desktop"})
        route = "/v1/web-body/history"
        async with self.client.get(route, headers=self.headers) as response:
            self.assertEqual(response.status, 503)
        await self.post("session")
        prompt = await self.post("input", json={"type": "text", "text": "From Android"})
        events = await self.poll(2)
        self.assertEqual(events[0]["type"], "history_saved")
        self.assertEqual(events[0]["input_event_id"], prompt["input_event_id"])
        self.assertEqual(events[0]["message_id"], 2)
        self.assertEqual(events[1]["message_id"], 3)
        headers = {**self.headers, "X-Alfador-Web-Session": "d" * 32}
        async with self.client.get(route + "?before=3", headers=headers) as response:
            self.assertEqual(response.status, 200)
            messages = (await response.json())["messages"]
        self.assertEqual([row["text"] for row in messages], ["From Desktop", "From Android"])
        self.assertEqual(WebHistory(self.history_path, "7").page(100), ([], None))
        async with self.client.post("/v1/web-body/input", data=b"recording fixture",
                                    headers={**self.headers, "Content-Type": "audio/webm"}) as response:
            self.assertEqual(response.status, 200)
        events = await self.poll(5)
        transcript = next(event for event in events if event["type"] == "transcript")
        voice_receipt = next(event for event in events if event["type"] == "history_saved"
                             and event["message_id"] == 4)
        self.assertEqual(transcript["text"], "Spoken question")
        self.assertEqual(transcript["input_event_id"], voice_receipt["input_event_id"])
