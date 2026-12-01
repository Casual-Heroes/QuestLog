"""Private Server B adapter for the QuestLog browser body and Core AI actor."""

import asyncio
import json
import logging
import os
import re
import sqlite3
import time
from collections import deque
from hmac import compare_digest
from pathlib import Path
from uuid import uuid4

from aiohttp import ClientError, ClientSession, ClientTimeout, FormData, WSMsgType, WSServerHandshakeError, web
from yarl import URL

from .web_history import WebHistory

SCHEMA = "alfador.web-body.v1"
ID = re.compile(r"[a-f0-9]{32}")
ACCESS = re.compile(r"[A-Za-z0-9_-]{43}")
MAX_RECORDING = 2 * 1024 * 1024
MAX_AUDIO = 8 * 1024 * 1024
SPOKEN_INPUT_LIMIT = 600  # Active Core's non-direct-text contract.
MIME = {"audio/webm": "webm", "audio/wav": "wav", "audio/ogg": "ogg", "audio/mp4": "mp4"}
HEADERS = {"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"}
LOG = logging.getLogger(__name__)
MAX_MESSAGE_ID = 2**53 - 1
CORE_HISTORY = "alfador.ai-conversation-history.v1"
HISTORY_RECEIPT = "conversation.history.appended"
HISTORY_CURSOR = "X-Alfador-History-Before"


def history_id(value):
    return type(value) is int and 0 < value <= MAX_MESSAGE_ID


def ack(**fields):
    return web.json_response({"schema": SCHEMA, **fields}, headers=HEADERS)


def other_browser():
    return web.HTTPConflict(
        text=json.dumps({"schema": SCHEMA, "code": "web_session_in_use"}),
        content_type="application/json", headers=HEADERS,
    )


class Body:
    def __init__(self, identity, history=None):
        self.identity = identity
        self.history = history
        self.core_history = False
        self.ws = None
        self.connection = None
        self.reader = None
        self.stt = None
        self.last_seen = time.monotonic()
        self.reminder_voice = False
        self.audible_reply = False
        self.next_reminder_ready = 0
        self.events = deque(maxlen=48)
        self.audio = {}
        self.pending_replies = set()
        # A browser can retain its cursor across a process restart.
        self.cursor = (time.time_ns() // 1_000_000) * 1000
        self.speech_generation = 0
        self.epoch = None
        self.renewal = None
        self.research_enabled = False
        self.research_review = None

    def connected(self):
        return self.ws is not None and not self.ws.closed and self.expires_at > time.time()

    def save_message(self, role, text):
        if self.history is None:
            return {}
        try:
            return {"message_id": self.history.append(role, text)}
        except sqlite3.Error:
            LOG.error("Alfador web history write failed")
            return {"history_unsaved": True}

    def push(self, kind, text=None, response_id=None, audio_status=None,
             message_id=None, input_event_id=None):
        self.cursor += 1
        event = {"type": kind, "cursor": self.cursor}
        if text is not None:
            event["text"] = text[:4000] if kind == "transcript" else text[:12000]
            if kind in ("transcript", "reply"):
                role = "user" if kind == "transcript" else "assistant"
                event.update(self.save_message(role, event["text"]))
        if response_id is not None:
            event["response_id"] = response_id
        if audio_status is not None:
            event["audio_status"] = audio_status
        if message_id is not None:
            event["message_id"] = message_id
        if input_event_id is not None:
            event["input_event_id"] = input_event_id
        self.events.append(event)

    def consume(self, event):
        if event.get("session_id") != self.session:
            return
        if event.get("type") == "error":
            self.push("error", "Core could not accept the request.")
            return
        value = event.get("payload")
        if event.get("type") != "core.event" or not isinstance(value, dict):
            return
        saved = value.get("history_id")
        message_id = saved if self.core_history and history_id(saved) else None
        if self.research_enabled and value.get("action") == "AI_RESEARCH_SESSION" and value.get("type") == "STATE_UPDATE":
            research = value.get("research")
            url = None
            if isinstance(research, dict) and research.get("status") == "pending":
                session_id = research.get("session_id")
                if isinstance(session_id, str) and ACCESS.fullmatch(session_id):
                    candidate = f"/alfador-ai/research/{session_id}/"
                    if research.get("review_url") == candidate:
                        url = candidate
            if self.research_review != url:
                self.research_review = url
                self.push("research_review")
                self.events[-1]["review_url"] = url
        if value.get("type") == HISTORY_RECEIPT:
            input_id = value.get("input_event_id")
            if message_id and isinstance(input_id, str) and ID.fullmatch(input_id):
                self.push("history_saved", message_id=message_id, input_event_id=input_id)
            return
        if value.get("stop_audio") is True:
            self.audio.clear()
            self.pending_replies.clear()
            self.push("stop_audio")
        if value.get("type") == "companion_delivery_cancel":
            response = value.get("response_id")
            if isinstance(response, str) and response in self.pending_replies:
                self.pending_replies.remove(response)
                self.push("reply_audio", audio_status="cancelled")
            return
        if value.get("type") not in ("companion_response", "companion_text"):
            return
        text = value.get("text")
        if not isinstance(text, str) or not text:
            return
        response = value.get("response_id")
        audio = value.get("audio_url") or value.get("audioUrl")
        status = value.get("audio_status")
        valid_response = isinstance(response, str) and ID.fullmatch(response)
        if value["type"] == "companion_text" and valid_response:
            # Core publishes the answer once, then the matching WAV result.
            self.pending_replies = {response}
            self.push("reply", text, message_id=message_id, audio_status=(
                status if status in ("text_only", "pending") else "unavailable"
            ))
            return
        already_displayed = valid_response and response in self.pending_replies
        if already_displayed:
            self.pending_replies.remove(response)
        kind = "reply_audio" if already_displayed else "reply"
        # Reconstruct the private fixed path. Never fetch a URL from a model or client.
        if valid_response and audio == f"/v1/ai/audio/{response}.mp3":
            self.audio[response] = time.monotonic() + 120
            if len(self.audio) > 8:
                self.audio.pop(next(iter(self.audio)))
            self.push(kind, None if already_displayed else text, response, message_id=message_id)
        else:
            self.push(kind, None if already_displayed else text, message_id=message_id,
                      audio_status="text_only" if status == "text_only" else "unavailable")

    async def close(self):
        tasks = [task for task in (self.stt, self.reader) if task and not task.done()]
        for task in tasks:
            task.cancel()
        if self.ws is not None:
            await self.ws.close()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self.ws = None
        self.audio.clear()
        self.pending_replies.clear()
        self.renewal = None
        self.research_enabled = False
        self.research_review = None


class Gateway:
    def __init__(self, *, owner, service_token, core_origin, history_path=None, core_history=False):
        self.owner = owner
        self.service_token = service_token
        self.origin = URL(core_origin)
        local_core = self.origin.scheme == "http" and self.origin.host == "127.0.0.1"
        existing_core = str(self.origin.origin()) == "https://alfador.casual-heroes.com"
        if (not (local_core or existing_core) or self.origin.raw_path != "/" or self.origin.query_string
                or self.origin.fragment or self.origin.user is not None):
            raise ValueError("Core origin must be loopback or the existing Alfador HTTPS origin")
        if not re.fullmatch(r"[1-9][0-9]{0,18}", owner) or len(service_token) < 32:
            raise ValueError("An owner and scoped relay credential are required")
        self.body = None
        self.core_history = core_history
        if history_path is not None and core_history:
            raise ValueError("Alfador history requires one active source")
        self.history = WebHistory(history_path, owner) if history_path is not None else None
        if self.history is not None:
            self.history.initialize()
        self.connect_lock = asyncio.Lock()

    def authorize(self, request):
        tokens = request.headers.getall("Authorization", [])
        owners = request.headers.getall("X-Alfador-Web-Owner", [])
        sessions = request.headers.getall("X-Alfador-Web-Session", [])
        if (len(tokens) != 1 or owners != [self.owner] or len(sessions) != 1
                or not ID.fullmatch(sessions[0])
                or not compare_digest(tokens[0].encode(), ("Bearer " + self.service_token).encode())):
            raise web.HTTPNotFound(headers=HEADERS)
        return sessions[0]

    async def lifetime(self, _app):
        async with ClientSession(timeout=ClientTimeout(total=45, connect=3)) as client:
            self.client = client
            cleanup = asyncio.create_task(self.reap())
            try:
                yield
            finally:
                cleanup.cancel()
                await asyncio.gather(cleanup, return_exceptions=True)
                if self.body:
                    await self.body.close()

    async def reap(self):
        while True:
            await asyncio.sleep(15)
            async with self.connect_lock:
                if self.body and time.monotonic() - self.body.last_seen > 120:
                    await self.body.close()
                    self.body = None

    async def send(self, body, kind, payload=None):
        event_id = uuid4().hex
        await body.ws.send_json({
            "type": kind, "version": "1.0", "event_id": event_id,
            "device_id": body.device, "session_id": body.session,
            "timestamp": time.time(), "payload": payload or {},
        })
        return event_id

    async def listen(self, body):
        try:
            async for message in body.ws:
                if message.type == WSMsgType.TEXT:
                    event = message.json()
                    if isinstance(event, dict):
                        body.consume(event)
        except (ClientError, ConnectionError, ValueError):
            await body.ws.close()

    async def session(self, request):
        identity = self.authorize(request)
        if request.query or request.content_type != "application/json":
            raise web.HTTPBadRequest(headers=HEADERS)
        raw = bytearray()
        async for chunk in request.content.iter_chunked(512):
            raw.extend(chunk)
            if len(raw) > 512:
                raise web.HTTPBadRequest(headers=HEADERS)
        try:
            value = json.loads(raw)
        except (ValueError, UnicodeError):
            raise web.HTTPBadRequest(headers=HEADERS) from None
        device = f"questlog-web-{self.owner}-{identity}"
        required = {"device_id", "access_token", "expires_at"}
        if (not isinstance(value, dict) or not required <= set(value) <= required | {"takeover", "research"}
                or value["device_id"] != device or not isinstance(value["access_token"], str)
                or not ACCESS.fullmatch(value["access_token"])
                or type(value.get("takeover", False)) is not bool
                or type(value.get("research", False)) is not bool
                or type(value["expires_at"]) is not int or not time.time() < value["expires_at"] <= time.time() + 610):
            raise web.HTTPBadRequest(headers=HEADERS)
        async with self.connect_lock:
            body = self.body
            releasing_slot = False
            if body and body.identity != identity:
                if (body.connected() and time.monotonic() - body.last_seen <= 120
                        and not value.get("takeover", False)):
                    raise other_browser()
                self.body = None
                releasing_slot = body.connected()
                await body.close()
                body = None
            if not body:
                self.body = body = Body(identity, self.history)
            requested_research = value.get("research", False)
            if body.connected() and requested_research != body.research_enabled:
                releasing_slot = True
                await body.close()
                body.events.clear()
            if (body.connected() and body.epoch is not None
                    and body.expires_at <= time.time() + 120
                    and value["expires_at"] > body.expires_at):
                try:
                    await self.renew(body, value)
                except (ClientError, TimeoutError, ValueError, TypeError, AttributeError):
                    raise web.HTTPServiceUnavailable(headers=HEADERS) from None
            if (not body.connected() or body.epoch is None and body.expires_at <= time.time() + 30
                    and value["expires_at"] > body.expires_at):
                await body.close()
                body.device = device
                body.expires_at = value["expires_at"]
                body.core_headers = {"Authorization": "Bearer " + value["access_token"], "X-Alfador-Device": device}
                try:
                    async with asyncio.timeout(6):
                        try:
                            body.ws = await self.open_core(body)
                        except WSServerHandshakeError as exc:
                            if exc.status != 429 or not releasing_slot:
                                raise
                            # Core may still be removing the old per-owner actor.
                            await asyncio.sleep(.35)
                            body.ws = await self.open_core(body)
                        hello = await body.ws.receive_json(timeout=3)
                    data = hello.get("payload", {})
                    receipt = data.get("ai_connection") or {}
                    connection = receipt.get("connection_id", "")
                    session = hello.get("session_id", "")
                    if (hello.get("type") != "core.hello" or data.get("device_id") != device
                            or receipt.get("authorization") != "server_a_verified"
                            or not ID.fullmatch(connection) or not ID.fullmatch(session)):
                        raise ValueError("Invalid Core hello")
                    caps = receipt.get("capabilities")
                    body.research_enabled = isinstance(caps, dict) and caps.get("game_research") is True
                    if requested_research != body.research_enabled:
                        raise ValueError("Core research capability mismatch")
                    body.connection, body.session = connection, session
                    history = data.get("conversation_history")
                    body.core_history = self.core_history and history == {
                        "schema": CORE_HISTORY, "path": "/v1/ai/history",
                        "receipt_type": HISTORY_RECEIPT, "cursor_header": HISTORY_CURSOR,
                        "page_size": 20,
                    }
                    body.reminder_voice = data.get("reminder_voice") == "alfador.reminder-voice.v1"
                    capability = data.get("authorization_renewal")
                    epoch = capability.get("epoch") if isinstance(capability, dict) else None
                    body.epoch = epoch if type(epoch) is int and 0 <= epoch < 2147483647 else None
                    # Tap-to-talk is explicit address on this isolated browser actor.
                    if data.get("mode") == "WAKE_ONLY" and data.get("is_muted") is False:
                        await self.send(body, "mode.set", {"mode": "ACTIVE"})
                    await self.send(body, "response.delivery.configure", {"contract": "chat_audio.v1"})
                    body.reader = asyncio.create_task(self.listen(body))
                except (ClientError, ConnectionError, TimeoutError, ValueError, TypeError, AttributeError):
                    await body.close()
                    raise web.HTTPServiceUnavailable(headers=HEADERS) from None
            body.last_seen = time.monotonic()
        cutoff = {"event_cursor": body.cursor} if self.history is not None or self.core_history else {}
        if body.research_enabled:
            cutoff.update(research_enabled=True, research_review=body.research_review)
        return ack(ready=True, renew_in=max(5, min(600, int(body.expires_at - time.time() - 110))), **cutoff)

    async def open_core(self, body):
        return await self.client.ws_connect(
            self.origin.with_path("/v1/ai/ws"), headers=body.core_headers,
            heartbeat=25, max_msg_size=65536,
        )

    async def renew(self, body, credential):
        if body.renewal is None:
            body.renewal = (str(uuid4()), credential)
        request_id, candidate = body.renewal
        payload = {
            "schema": "alfador.ai-renewal-request.v1", "request_id": request_id,
            "expected_epoch": body.epoch, "access_token": candidate["access_token"],
        }
        async with asyncio.timeout(6):
            async with self.client.post(
                self.origin.with_path("/v1/ai/connection/renew"), json=payload,
                headers=self.audio_headers(body), allow_redirects=False,
            ) as response:
                if response.status != 200:
                    raise ValueError("Core renewal rejected")
                raw = bytearray()
                async for chunk in response.content.iter_chunked(2048):
                    raw.extend(chunk)
                    if len(raw) > 8192:
                        raise ValueError("Core renewal receipt too large")
                reply = json.loads(raw)
        connection = reply.get("connection") or {}
        if (reply.get("schema") != "alfador.ai-renewal-receipt.v1"
                or reply.get("request_id") != request_id or reply.get("connection_id") != body.connection
                or reply.get("state_preserved") is not True or reply.get("epoch") != body.epoch + 1
                or connection.get("expires_at") != candidate["expires_at"]):
            raise ValueError("Core renewal receipt mismatch")
        body.core_headers["Authorization"] = "Bearer " + candidate["access_token"]
        body.expires_at = candidate["expires_at"]
        body.epoch += 1
        body.renewal = None

    def current(self, request):
        identity = self.authorize(request)
        body = self.body
        if body and body.identity != identity and body.connected():
            raise other_browser()
        if body is None or body.identity != identity or not body.connected():
            raise web.HTTPServiceUnavailable(headers=HEADERS)
        body.last_seen = time.monotonic()
        return body

    async def events(self, request):
        body = self.current(request)
        after = request.query.get("after", "0")
        if (set(request.query) - {"after"} or len(request.query) > 1
                or not re.fullmatch(r"[0-9]{1,16}", after)):
            raise web.HTTPBadRequest(headers=HEADERS)
        now = time.monotonic()
        if body.reminder_voice and body.audible_reply and now >= body.next_reminder_ready:
            body.next_reminder_ready = now + 10
            try:
                await self.send(body, "reminder.voice_ready")
            except (ClientError, ConnectionError, RuntimeError):
                pass  # Optional reminder readiness never breaks chat polling.
        return ack(events=[event for event in body.events if event["cursor"] > int(after)][:8])

    async def read_history(self, request):
        self.authorize(request)
        before = request.query.get("before", str(MAX_MESSAGE_ID + 1))
        if (set(request.query) - {"before"} or len(request.query) > 1
                or not re.fullmatch(r"[1-9][0-9]{0,15}", before)
                or int(before) > MAX_MESSAGE_ID + 1):
            raise web.HTTPBadRequest(headers=HEADERS)
        if self.core_history:
            return await self.read_core_history(request.query.get("before"))
        if self.history is None:
            raise web.HTTPServiceUnavailable(headers=HEADERS)
        try:
            messages, next_before = self.history.page(int(before))
        except sqlite3.Error:
            LOG.error("Alfador web history read failed")
            raise web.HTTPServiceUnavailable(headers=HEADERS) from None
        return ack(messages=messages, next_before=next_before)

    async def read_core_history(self, before):
        # authorize() has verified this request's account against the relay's
        # single configured owner. Only that owner's web actor makes the read.
        body = self.body
        if body is None or not body.connected() or not body.core_history:
            raise web.HTTPServiceUnavailable(headers=HEADERS)
        headers = self.audio_headers(body)
        if before is not None:
            headers[HISTORY_CURSOR] = before
        try:
            async with asyncio.timeout(7), self.client.get(
                self.origin.with_path("/v1/ai/history"), headers=headers, allow_redirects=False,
            ) as response:
                if response.status != 200 or response.content_type != "application/json":
                    raise ValueError("Core history unavailable")
                raw = bytearray()
                async for chunk in response.content.iter_chunked(65536):
                    raw.extend(chunk)
                    if len(raw) > 3 * 1024 * 1024:
                        raise ValueError("Core history exceeded size limit")
                page = json.loads(raw)
                if (not isinstance(page, dict) or page.get("schema") != CORE_HISTORY
                        or type(page.get("messages")) is not list or len(page["messages"]) > 20
                        or "next_before" not in page or self.body is not body or not body.connected()):
                    raise ValueError("Invalid Core history")
                return ack(messages=page["messages"], next_before=page["next_before"])
        except (ClientError, TimeoutError, ValueError):
            raise web.HTTPServiceUnavailable(headers=HEADERS) from None

    def audio_headers(self, body):
        return {**body.core_headers, "X-Alfador-AI-Connection": body.connection}

    async def transcribe(self, body, recording, mime, generation):
        form = FormData()
        form.add_field("audio", recording, filename="utterance." + MIME[mime], content_type=mime)
        try:
            async with self.client.post(self.origin.with_path("/v1/ai/stt"),
                                        data=form, headers=self.audio_headers(body),
                                        allow_redirects=False) as response:
                if response.status != 200:
                    raise ValueError("STT rejected")
                raw = bytearray()
                async for chunk in response.content.iter_chunked(8192):
                    raw.extend(chunk)
                    if len(raw) > 32768:
                        raise ValueError("STT too large")
                text = json.loads(raw).get("text", "")
            if body.speech_generation != generation or body.ws.closed:
                return
            if not isinstance(text, str) or not text.strip():
                body.push("error", "Core did not hear a usable prompt.")
                return
            text = text.strip()[:4000]
            event_id = await self.send(body, "utterance.final", {"text": text})
            body.push("transcript", text, input_event_id=event_id if body.core_history else None)
        except (ClientError, ConnectionError, TimeoutError, ValueError, AttributeError):
            if body.speech_generation == generation:
                body.push("error", "Core could not transcribe the recording.")

    async def input(self, request):
        body = self.current(request)
        if request.query:
            raise web.HTTPBadRequest(headers=HEADERS)
        if request.content_type in MIME:
            generation = body.speech_generation
            recording = await request.read()
            if self.current(request) is not body:
                raise web.HTTPServiceUnavailable(headers=HEADERS)
            if not recording:
                raise web.HTTPBadRequest(headers=HEADERS)
            if body.stt and not body.stt.done():
                raise web.HTTPTooManyRequests(headers=HEADERS)
            if generation != body.speech_generation:
                raise web.HTTPConflict(headers=HEADERS)
            body.stt = asyncio.create_task(
                self.transcribe(body, recording, request.content_type, generation)
            )
            return ack(accepted=True)
        if request.content_type != "application/json":
            raise web.HTTPUnsupportedMediaType(headers=HEADERS)
        raw = bytearray()
        async for chunk in request.content.iter_chunked(4096):
            raw.extend(chunk)
            if len(raw) > 20000:
                raise web.HTTPBadRequest(headers=HEADERS)
        try:
            event = json.loads(raw)
        except (ValueError, UnicodeError):
            raise web.HTTPBadRequest(headers=HEADERS) from None
        if not isinstance(event, dict):
            raise web.HTTPBadRequest(headers=HEADERS)
        if self.current(request) is not body:
            raise web.HTTPServiceUnavailable(headers=HEADERS)
        kind = event.get("type")
        text = event.get("text")
        if kind == "text" and isinstance(text, str) and 0 < len(text.strip()) <= 4000:
            body.speech_generation += 1
            if body.stt and not body.stt.done():
                body.stt.cancel()
            text = text.strip()
            # This private ACTIVE browser actor can use Core's existing voiced
            # turn path. Keep longer prompts intact on Core's text-only path.
            kind = "utterance.final" if len(text) <= SPOKEN_INPUT_LIMIT else "text.submit"
            payload = {"text": text}
            if kind == "utterance.final":
                payload["input_mode"] = "typed"
            event_id = await self.send(body, kind, payload)
            receipt = {"input_event_id": event_id} if body.core_history else body.save_message("user", text)
            return ack(accepted=True, **receipt)
        elif kind in ("interrupt", "speech.started", "speech.ended"):
            if kind != "speech.ended":
                body.speech_generation += 1
                if body.stt and not body.stt.done():
                    body.stt.cancel()
            await self.send(body, "client.interrupt" if kind == "interrupt" else kind)
        elif kind in ("playback.started", "playback.completed", "playback.stopped"):
            identity = event.get("response_id")
            if not isinstance(identity, str) or not ID.fullmatch(identity):
                raise web.HTTPBadRequest(headers=HEADERS)
            if body.audio.get(identity, 0) <= time.monotonic():
                return ack(accepted=True)
            if kind == "playback.completed":
                body.audible_reply = True
                await self.send(body, kind, {"response_id": identity})
                body.audio.pop(identity, None)
            elif kind == "playback.stopped":
                body.audio.pop(identity, None)
        else:
            raise web.HTTPBadRequest(headers=HEADERS)
        return ack(accepted=True)

    async def audio(self, request):
        body = self.current(request)
        identity = request.match_info["response_id"]
        if (request.query or not ID.fullmatch(identity)
                or body.audio.get(identity, 0) <= time.monotonic()):
            raise web.HTTPNotFound(headers=HEADERS)
        try:
            async with self.client.get(
                self.origin.with_path(f"/v1/ai/audio/{identity}.mp3"),
                headers=self.audio_headers(body), allow_redirects=False,
            ) as response:
                if response.status != 200 or response.content_type != "audio/mpeg":
                    raise web.HTTPNotFound(headers=HEADERS)
                raw = bytearray()
                async for chunk in response.content.iter_chunked(65536):
                    raw.extend(chunk)
                    if len(raw) > MAX_AUDIO:
                        raise web.HTTPNotFound(headers=HEADERS)
        except (ClientError, TimeoutError):
            raise web.HTTPServiceUnavailable(headers=HEADERS) from None
        if self.current(request) is not body:
            raise web.HTTPServiceUnavailable(headers=HEADERS)
        return web.Response(body=bytes(raw), content_type="audio/mpeg", headers=HEADERS)

    def app(self):
        app = web.Application(client_max_size=MAX_RECORDING + 1)
        app.cleanup_ctx.append(self.lifetime)
        app.add_routes([
            web.post("/v1/web-body/session", self.session),
            web.get("/v1/web-body/events", self.events),
            web.get("/v1/web-body/history", self.read_history),
            web.post("/v1/web-body/input", self.input),
            web.get("/v1/web-body/audio/{response_id}", self.audio),
        ])
        return app


def main():
    state = os.environ.get("STATE_DIRECTORY")
    history_source = os.environ.get("ALFADOR_WEB_HISTORY_SOURCE", "relay")
    if history_source not in ("relay", "core"):
        raise ValueError("Invalid Alfador history source")
    adapter = Gateway(
        owner=os.environ["ALFADOR_WEB_OWNER_ID"],
        service_token=os.environ["ALFADOR_WEB_CORE_TOKEN"],
        core_origin=os.environ["ALFADOR_WEB_LOCAL_CORE_ORIGIN"],
        history_path=Path(state) / "history.sqlite3" if state and history_source == "relay" else None,
        core_history=history_source == "core",
    )
    web.run_app(adapter.app(), host="127.0.0.1", port=9782, access_log=None)


if __name__ == "__main__":
    main()
