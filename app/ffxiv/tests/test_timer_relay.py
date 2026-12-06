import json
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import call, patch

import requests
from django.test import RequestFactory, SimpleTestCase, override_settings
from django.urls import reverse
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.ffxiv import views_timer_relay as relay

SECRET = "synthetic-relay-fixture-" * 2
WEBHOOK = "https://discord.com/api/webhooks/1234/fixture"
OCCURRENCE = 1593302400 + 88 * 7200
NOW = OCCURRENCE - 30


@override_settings(FFXIV_TIMER_RELAY_SECRET=SECRET)
class TimerRelayTests(SimpleTestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://")
        self.addCleanup(self.engine.dispose)
        for model in (relay.WebSiteConfig, relay.WebFluxerGuildChannel, relay.WebFluxerWebhookConfig):
            model.__table__.create(self.engine)
        with Session(self.engine) as db, db.begin():
            db.add(relay.WebFluxerGuildChannel(guild_id="11", channel_id="22", channel_name="Timers", synced_at=0))
            db.add(relay.WebFluxerWebhookConfig(
                event_type="ffxiv_ocean", label="Ocean", guild_id="11", channel_id="22",
                discord_webhook_url="fernet:fixture", is_enabled=True, created_at=0, updated_at=0,
                message_template='{"mode": "digest"}',
            ))

        @contextmanager
        def session():
            with Session(self.engine) as db, db.begin():
                yield db

        self.enterContext(patch.object(relay, "get_db_session", session))
        self.enterContext(patch.object(relay.time, "time", return_value=NOW))
        self.limit = self.enterContext(patch.object(relay, "is_ratelimited", return_value=False))
        self.decrypt = self.enterContext(patch.object(relay, "read_webhook_secret", return_value=WEBHOOK))
        self.send = self.enterContext(patch.object(relay.requests, "post", return_value=SimpleNamespace(status_code=204)))
        self.payload = {
            "event": "ffxiv_ocean", "guild_id": "11", "channel_id": "22", "slot": "ocean",
            "occurrence": OCCURRENCE,
            "embed": {"title": "Ocean Fishing", "url": relay.TIMER_URLS["ffxiv_ocean"],
                      "description": "Registration is open", "color": 100, "fields": [
                          {"name": "Stops", "value": "Three", "inline": False}],
                      "footer": {"text": "QuestLog"}},
        }

    def request(self, *, secret=SECRET, payload=None):
        url = reverse("api_ffxiv_timer_discord_relay")
        self.assertEqual(url, "/api/internal/ffxiv/timer-relay/")
        req = RequestFactory().post(
            url, self.payload if payload is None else payload,
            content_type="application/json", HTTP_X_FFXIV_TIMER_SECRET=secret,
        )
        return relay.api_ffxiv_timer_discord_relay(req)

    def test_relay_uses_the_saved_url_and_deduplicates_confirmed_delivery(self):
        response = self.request()
        self.assertJSONEqual(response.content, {"ok": True, "delivery": "sent"})
        self.assertJSONEqual(self.request().content, {"ok": True, "delivery": "already_sent"})
        self.assertEqual(self.decrypt.call_args_list, [call("fernet:fixture"), call("fernet:fixture")])
        self.send.assert_called_once()
        self.assertEqual(self.send.call_args.args, (WEBHOOK,))
        self.assertFalse(self.send.call_args.kwargs["allow_redirects"])
        self.assertEqual(self.send.call_args.kwargs["json"]["allowed_mentions"], {"parse": []})
        self.assertNotIn(WEBHOOK, response.content.decode())

    def test_requires_dedicated_secret_and_exact_bound_channel(self):
        self.assertEqual(self.request(secret="wrong").status_code, 401)
        self.assertEqual(self.request(payload={**self.payload, "guild_id": "33"}).status_code, 404)
        self.assertEqual(self.request(payload={**self.payload, "channel_id": "33"}).status_code, 404)
        self.send.assert_not_called()
        self.decrypt.assert_not_called()

    @override_settings(QUEST_CONTROL_FLUXER_SECRET=SECRET)
    def test_rejects_reusing_the_quest_control_credential(self):
        self.assertEqual(self.request().status_code, 401)
        self.send.assert_not_called()

    def test_disabled_destination_is_rejected(self):
        with Session(self.engine) as db, db.begin():
            db.query(relay.WebFluxerWebhookConfig).one().is_enabled = False
        self.assertEqual(self.request().status_code, 404)
        self.send.assert_not_called()

    def test_rejects_arbitrary_destination_mention_and_expired_occurrence(self):
        self.assertEqual(self.request(payload={**self.payload, "discord_url": WEBHOOK}).status_code, 400)
        self.payload["embed"]["description"] = "@everyone"
        self.assertEqual(self.request().status_code, 400)
        self.payload["embed"]["description"] = "Already over"
        self.payload["occurrence"] = OCCURRENCE - 7200
        self.assertEqual(self.request().status_code, 409)
        self.send.assert_not_called()

    def test_size_limit_allowed_families_and_rate_limit(self):
        oversized = {**self.payload, "embed": {**self.payload["embed"], "description": "a" * relay.BODY_LIMIT}}
        self.assertEqual(self.request(payload=oversized).status_code, 413)
        self.assertEqual(self.request(payload={**self.payload, "event": "ffxiv_hunt"}).status_code, 400)
        self.limit.return_value = True
        self.assertEqual(self.request().status_code, 429)
        self.send.assert_not_called()

    def test_does_not_retry_an_unconfirmed_discord_post(self):
        self.send.side_effect = requests.Timeout
        self.assertEqual(self.request().status_code, 502)
        self.assertEqual(self.request().status_code, 409)
        self.send.assert_called_once()

    def test_definite_rate_limit_retries_after_provider_delay(self):
        limited = SimpleNamespace(status_code=429, json=lambda: {"retry_after": 1})
        self.send.side_effect = [limited, SimpleNamespace(status_code=204)]
        self.assertEqual(self.request().status_code, 429)
        self.assertEqual(self.request().status_code, 429)
        with patch.object(relay.time, "time", return_value=NOW + 2):
            self.assertJSONEqual(self.request().content, {"ok": True, "delivery": "sent"})
        self.assertEqual(self.send.call_count, 2)

    def set_ocean_options(self, options):
        with Session(self.engine) as db, db.begin():
            cfg = db.query(relay.WebFluxerWebhookConfig).filter_by(event_type="ffxiv_ocean").one()
            cfg.message_template = None if options is None else json.dumps(options)

    def make_board_request(self, event, now=NOW, *, options=None, old_slot=None,
                           webhook="fernet:fixture", guild="11"):
        with Session(self.engine) as db, db.begin():
            cfg = db.query(relay.WebFluxerWebhookConfig).filter_by(event_type=event).first()
            if cfg is None:
                db.add(relay.WebFluxerWebhookConfig(
                    event_type=event, label=event, guild_id="11", channel_id="22",
                    discord_webhook_url=webhook, is_enabled=True, created_at=0, updated_at=0,
                    message_template=json.dumps(options) if options is not None else None,
                ))
        with patch.object(relay.time, "time", return_value=now):
            payload = {**self.payload, "event": event, "slot": old_slot or "board",
                       "occurrence": now, "embed": None, "guild_id": guild}
            return self.request(payload=payload)

    def test_reset_board_creates_once_and_edits_same_message_next_day(self):
        result = SimpleNamespace(status_code=200, json=lambda: {"id": "67890"})
        self.send.return_value = result
        with patch.object(relay.requests, "patch", return_value=result) as edit:
            self.assertJSONEqual(self.make_board_request("ffxiv_resets").content, {"ok": True, "delivery": "updated"})
            fields = self.send.call_args.kwargs["json"]["embeds"][0]["fields"]
            self.assertEqual([field["name"] for field in fields], ["Just Reset", "Next Reset"])
            self.assertIn("**Weekly**", fields[1]["value"])
            self.assertEqual(self.send.call_args.kwargs["params"], {"wait": "true"})
            self.assertJSONEqual(self.make_board_request("ffxiv_resets", NOW + 30).content,
                                 {"ok": True, "delivery": "unchanged"})
            edit.assert_not_called()
            self.assertEqual(self.make_board_request("ffxiv_resets", NOW + 86400).status_code, 200)
            self.assertEqual(edit.call_args.args, (WEBHOOK + "/messages/67890",))
            self.send.assert_called_once()

    def test_board_deletion_recovers_only_after_discord_confirms_missing_message(self):
        self.send.return_value = SimpleNamespace(status_code=200, json=lambda: {"id": "67890"})
        self.assertEqual(self.make_board_request("ffxiv_resets").status_code, 200)
        missing = SimpleNamespace(status_code=404, json=lambda: {"code": 10008})
        with patch.object(relay.requests, "patch", return_value=missing):
            self.assertEqual(self.make_board_request("ffxiv_resets", NOW + 86400).status_code, 409)
        self.assertEqual(self.make_board_request("ffxiv_resets", NOW + 86430).status_code, 200)
        self.assertEqual(self.send.call_count, 2)

    def test_unknown_board_creation_is_never_reposted(self):
        self.send.side_effect = requests.Timeout
        self.assertEqual(self.make_board_request("ffxiv_resets").status_code, 502)
        self.assertEqual(self.make_board_request("ffxiv_resets", NOW + 86400).status_code, 409)
        self.send.assert_called_once()

    def test_off_and_legacy_per_node_posts_are_suppressed(self):
        response = self.make_board_request("ffxiv_gathering", options={"mode": "off"})
        self.assertJSONEqual(response.content, {"ok": True, "delivery": "disabled"})
        response = self.make_board_request("ffxiv_gathering", old_slot="gather:21:0:active")
        self.assertEqual(response.status_code, 400)
        self.send.assert_not_called()

    def test_gathering_digest_groups_a_spawn_window_and_reuses_deduplication(self):
        from app.ffxiv.discord_timer_boards import gathering_nodes
        midnight = NOW // 4200 * 4200
        self.assertGreater(sum(0 in node["times"] for node in gathering_nodes()), 1)
        self.assertEqual(self.make_board_request("ffxiv_gathering", midnight + 15,
                                                options={"mode": "digest"}).status_code, 200)
        field = self.send.call_args.kwargs["json"]["embeds"][0]["fields"][0]
        self.assertEqual(field["name"], "Just Spawned")
        self.assertGreater(field["value"].count("?node="), 1)
        self.assertJSONEqual(self.make_board_request("ffxiv_gathering", midnight + 30).content,
                             {"ok": True, "delivery": "already_sent"})
        self.send.assert_called_once()

    def test_bad_stored_board_options_do_not_deliver(self):
        response = self.make_board_request("ffxiv_gathering", options={"job": "invalid"})
        self.assertJSONEqual(response.content, {"ok": True, "delivery": "disabled"})
        self.send.assert_not_called()

    def test_board_settings_filter_nodes_and_use_distinct_preview_windows(self):
        from app.ffxiv import discord_timer_boards as boards
        node = next(node for node in boards.gathering_nodes() if node["limitType"] == "Legendary")
        now = (NOW // 4200 * 4200) + node["times"][0] * 175 + 30
        options = boards.board_settings("ffxiv_gathering", {
            "sections": ["spawned", "active", "upcoming"], "job": node["job"],
            "expansion": int(node["patch"]), "kind": "Legendary", "items": node["items"][0],
        })
        embed, _ = boards.gathering_snapshot(options, now)
        spawned, active, upcoming = embed["fields"]
        self.assertIn(f'?node={node["id"]}', spawned["value"])
        self.assertNotIn(f'?node={node["id"]}', active["value"])
        self.assertIn(f'?node={node["id"]}', upcoming["value"])
        self.assertIn(f'<t:{now - 30 + node["uptime"] * 175 // 60}:R>', spawned["value"])

    def test_weekly_only_board_is_stable_through_daily_reset_and_localizes_times(self):
        from datetime import datetime, timezone
        from app.ffxiv import discord_timer_boards as boards
        tuesday = int(datetime(2026, 12, 8, 8, tzinfo=timezone.utc).timestamp())
        options = boards.board_settings("ffxiv_resets", {"cadences": ["weekly"]})
        before, _ = boards.reset_snapshot(options, tuesday - 1)
        after, _ = boards.reset_snapshot(options, tuesday)
        same, _ = boards.reset_snapshot(options, tuesday + 7 * 3600)
        self.assertIn(f"<t:{tuesday}:F>", before["fields"][1]["value"])
        self.assertIn(f"<t:{tuesday}:F>", after["fields"][0]["value"])
        self.assertNotIn("**Daily**", str(after["fields"]))
        self.assertEqual(after, same)

    @override_settings(FLUXER_BOT_TOKEN="fixture", FLUXER_API_BASE="https://api.fluxer.app", FLUXER_API_VERSION="1")
    def test_fluxer_board_can_create_and_edit_without_a_discord_webhook(self):
        result = SimpleNamespace(status_code=200, json=lambda: {"id": "67890"})
        self.send.return_value = result
        url = "https://api.fluxer.app/v1/channels/22/messages"
        with patch.object(relay.requests, "patch", return_value=result) as edit:
            response = self.make_board_request("ffxiv_resets", old_slot="fluxer-board", webhook=None)
            self.assertJSONEqual(response.content, {"ok": True, "delivery": "updated"})
            self.assertEqual(self.send.call_args.args, (url,))
            self.assertEqual(self.send.call_args.kwargs["headers"], {"Authorization": "Bot fixture"})
            self.assertNotIn("params", self.send.call_args.kwargs)
            self.assertFalse(self.send.call_args.kwargs["allow_redirects"])
            self.assertJSONEqual(
                self.make_board_request("ffxiv_resets", NOW + 30, old_slot="fluxer-board").content,
                {"ok": True, "delivery": "unchanged"},
            )
            edit.assert_not_called()
            self.assertEqual(self.make_board_request("ffxiv_resets", NOW + 86400,
                                                     old_slot="fluxer-board").status_code, 200)
            self.assertEqual(edit.call_args.args, (url + "/67890",))
        self.decrypt.assert_not_called()
        self.send.assert_called_once()

    @override_settings(FLUXER_BOT_TOKEN="fixture")
    def test_fluxer_board_rejects_other_guilds_and_respects_its_own_switch(self):
        args = {"old_slot": "fluxer-board", "options": {"mode": "live", "fluxer_mode": "off"}}
        self.assertEqual(self.make_board_request("ffxiv_gathering", guild="33", **args).status_code, 404)
        self.assertJSONEqual(self.make_board_request("ffxiv_gathering", **args).content,
                             {"ok": True, "delivery": "disabled"})
        self.send.assert_not_called()

    @override_settings(FLUXER_BOT_TOKEN="fixture")
    def test_fluxer_and_discord_board_receipts_are_independent(self):
        self.send.return_value = SimpleNamespace(status_code=200, json=lambda: {"id": "67890"})
        self.assertEqual(self.make_board_request("ffxiv_resets", old_slot="fluxer-board").status_code, 200)
        self.assertEqual(self.make_board_request("ffxiv_resets").status_code, 200)
        self.assertEqual(self.send.call_count, 2)

    @override_settings(FLUXER_BOT_TOKEN="fixture")
    def test_fluxer_digest_deduplicates_while_discord_is_off(self):
        midnight = NOW // 4200 * 4200
        args = {"old_slot": "fluxer-board", "options": {"mode": "off", "fluxer_mode": "digest"}, "webhook": None}
        self.assertEqual(self.make_board_request("ffxiv_gathering", midnight + 15, **args).status_code, 200)
        self.assertJSONEqual(self.make_board_request("ffxiv_gathering", midnight + 30, **args).content,
                             {"ok": True, "delivery": "already_sent"})
        embed = self.send.call_args.kwargs["json"]["embeds"][0]
        self.assertEqual([field["name"] for field in embed["fields"]], ["Just Spawned"])
        self.send.assert_called_once()

    def test_ocean_board_edits_same_message_at_registration_and_departure(self):
        from app.ffxiv.views_ffxiv import _OF_ROUTES, _get_window_index, _window_start

        self.set_ocean_options(None)
        result = SimpleNamespace(status_code=200, json=lambda: {"id": "67890"})
        self.send.return_value = result
        before_open = OCCURRENCE - 901
        with patch.object(relay.requests, "patch", return_value=result) as edit:
            response = self.make_board_request("ffxiv_ocean", before_open)
            self.assertJSONEqual(response.content, {"ok": True, "delivery": "updated"})
            embed = self.send.call_args.kwargs["json"]["embeds"][0]
            self.assertIn("Next Voyage", embed["title"])
            _, voyage = _get_window_index(OCCURRENCE)
            route = _OF_ROUTES[voyage % len(_OF_ROUTES)]
            self.assertIn(route["name"], embed["description"])
            self.assertIn(route["stops"][0], str(embed["fields"]))
            self.assertIn(f"<t:{OCCURRENCE - 900}:F>", str(embed["fields"]))

            self.assertEqual(self.make_board_request("ffxiv_ocean", OCCURRENCE - 900).status_code, 200)
            self.assertEqual(edit.call_args.args, (WEBHOOK + "/messages/67890",))
            self.assertIn("Registration Open", edit.call_args.kwargs["json"]["embeds"][0]["title"])
            self.assertJSONEqual(self.make_board_request("ffxiv_ocean", OCCURRENCE - 30).content,
                                 {"ok": True, "delivery": "unchanged"})

            self.assertEqual(self.make_board_request("ffxiv_ocean", OCCURRENCE).status_code, 200)
            self.assertEqual(edit.call_args.args, (WEBHOOK + "/messages/67890",))
            following = edit.call_args.kwargs["json"]["embeds"][0]
            self.assertIn("Next Voyage", following["title"])
            self.assertIn(f"<t:{_window_start(voyage + 1)}:F>", str(following["fields"]))
            self.send.assert_called_once()

    def test_ocean_registration_alert_is_optional_and_deduplicates_with_legacy_bot(self):
        self.assertJSONEqual(self.make_board_request("ffxiv_ocean", OCCURRENCE - 901).content,
                             {"ok": True, "delivery": "no_changes"})
        self.send.assert_not_called()
        self.assertJSONEqual(self.request().content, {"ok": True, "delivery": "sent"})
        self.assertJSONEqual(self.make_board_request("ffxiv_ocean", OCCURRENCE - 15).content,
                             {"ok": True, "delivery": "already_sent"})
        self.send.assert_called_once()

    @override_settings(FLUXER_BOT_TOKEN="fixture")
    def test_fluxer_ocean_board_can_use_live_mode_while_discord_is_off(self):
        self.set_ocean_options({"mode": "off"})
        self.send.return_value = SimpleNamespace(status_code=200, json=lambda: {"id": "67890"})
        self.assertJSONEqual(self.make_board_request("ffxiv_ocean").content, {"ok": True, "delivery": "disabled"})
        self.assertJSONEqual(self.make_board_request("ffxiv_ocean", old_slot="fluxer-board").content,
                             {"ok": True, "delivery": "updated"})
        self.assertTrue(self.send.call_args.args[0].endswith("/channels/22/messages"))
        self.send.assert_called_once()

    def test_default_live_mode_suppresses_legacy_registration_posts(self):
        self.set_ocean_options(None)
        self.assertJSONEqual(self.request().content, {"ok": True, "delivery": "disabled"})
        self.send.assert_not_called()

    def test_webhook_only_timers_use_the_saved_discord_destination(self):
        with Session(self.engine) as db, db.begin():
            ocean = db.query(relay.WebFluxerWebhookConfig).filter_by(event_type="ffxiv_ocean").one()
            ocean.guild_id = ocean.channel_id = ocean.message_template = None
            for event in ("ffxiv_gathering", "ffxiv_resets"):
                db.add(relay.WebFluxerWebhookConfig(
                    event_type=event, label=event, guild_id="", channel_id="",
                    discord_webhook_url="fernet:fixture", is_enabled=True, created_at=0, updated_at=0,
                ))

        self.send.return_value = SimpleNamespace(status_code=200, json=lambda: {"id": "67890"})
        for event in ("ffxiv_ocean", "ffxiv_gathering", "ffxiv_resets"):
            with self.subTest(event=event):
                payload = {**self.payload, "event": event, "slot": "board", "guild_id": "",
                           "channel_id": "", "occurrence": NOW, "embed": None}
                self.assertJSONEqual(self.request(payload=payload).content, {"ok": True, "delivery": "updated"})
                self.assertJSONEqual(self.request(payload=payload).content, {"ok": True, "delivery": "unchanged"})
                self.assertEqual(self.send.call_args.args, (WEBHOOK,))
        self.assertEqual(self.send.call_count, 3)

    def test_webhook_only_cannot_bypass_a_saved_fluxer_binding(self):
        payload = {**self.payload, "slot": "board", "guild_id": "", "channel_id": "",
                   "occurrence": NOW, "embed": None}
        self.assertEqual(self.request(payload=payload).status_code, 404)
        self.assertEqual(self.request(payload={**payload, "guild_id": "11"}).status_code, 400)
        self.assertEqual(self.request(payload={**payload, "slot": "fluxer-board"}).status_code, 400)
        self.assertEqual(self.request(payload=payload, secret="incorrect").status_code, 401)
        self.decrypt.assert_not_called()
        self.send.assert_not_called()

    def test_missing_or_stale_binding_cannot_select_another_destination(self):
        with Session(self.engine) as db, db.begin():
            db.query(relay.WebFluxerGuildChannel).delete()
        payload = {**self.payload, "slot": "board", "occurrence": NOW, "embed": None}
        self.assertEqual(self.request(payload=payload).status_code, 404)
        with Session(self.engine) as db, db.begin():
            cfg = db.query(relay.WebFluxerWebhookConfig).filter_by(event_type="ffxiv_ocean").one()
            cfg.guild_id = None
            cfg.channel_id = None
            cfg.discord_webhook_url = None
        self.assertEqual(self.request(payload={**payload, "guild_id": "", "channel_id": ""}).status_code, 404)
        self.decrypt.assert_not_called()
        self.send.assert_not_called()

    def test_webhook_only_registration_alert_still_obeys_its_window(self):
        with Session(self.engine) as db, db.begin():
            cfg = db.query(relay.WebFluxerWebhookConfig).filter_by(event_type="ffxiv_ocean").one()
            cfg.guild_id = cfg.channel_id = None
        payload = {**self.payload, "slot": "board", "guild_id": "", "channel_id": "", "embed": None}
        with patch.object(relay.time, "time", return_value=OCCURRENCE - 901):
            early = {**payload, "occurrence": OCCURRENCE - 901}
            self.assertJSONEqual(self.request(payload=early).content, {"ok": True, "delivery": "no_changes"})
        self.send.assert_not_called()
        payload["occurrence"] = NOW
        self.assertJSONEqual(self.request(payload=payload).content, {"ok": True, "delivery": "sent"})
        self.assertJSONEqual(self.request(payload=payload).content, {"ok": True, "delivery": "already_sent"})
        self.send.assert_called_once()
