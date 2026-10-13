from types import SimpleNamespace
from unittest.mock import patch

from django.template.loader import get_template
from django.test import SimpleTestCase

from app.questlog_web.connected_accounts import build_connected_account_groups
from app.questlog_web.steam_presence import build_game_presence_embed


class SteamPresenceCardTests(SimpleTestCase):
    def _user(self, **overrides):
        values = {
            "steam_id": "76561197976439306",
            "steam_username": "Ryven on Steam",
            "display_name": "Ryven",
            "username": "ryven",
            "id": 42,
            "allow_messages": True,
            "allow_play_together_requests": True,
            "track_hours_played": True,
        }
        values.update(overrides)
        return SimpleNamespace(**values)

    def test_card_is_human_readable_and_never_exposes_steam_id(self):
        game = SimpleNamespace(
            summary="Build, survive, and explore together.",
            game_modes=["Co-operative", "Multiplayer"],
            cover_url="https://images.igdb.com/igdb/image/upload/t_cover_big/test.jpg",
        )
        payload = build_game_presence_embed(
            self._user(), "Enshrouded", 1203620, game, friend_owner_count=3,
            journey={
                "name": "Return to the Shroud",
                "game_label": "Enshrouded",
                "url": "https://questlog.casual-heroes.com/soulslike/runs/public-token/",
                "session_deaths": 2,
                "total_deaths": 18,
                "current_boss": "The Fell Wispwyvern",
                "last_boss_defeated": "Scavenger Matron",
                "last_item_collected": "Legendary Sword",
                "last_item_collected_at": 1_700_000_500,
                "current_objective": "Find the Black Cradle Dungeon",
                "up_next": "Beat the Black Cradle Dungeon",
                "run_duration_sec": 7_393 * 60,
            },
            session_started_at=1_700_000_000,
            observed_at=1_700_007_500,
        )
        rendered = str(payload)
        self.assertIn("Ryven on Steam", rendered)
        self.assertIn("Co-operative", rendered)
        self.assertIn("store.steampowered.com/app/1203620", rendered)
        self.assertIn("play-together/request/42", rendered)
        self.assertIn("appid=1203620", rendered)
        self.assertIn("session=1700000000", rendered)
        self.assertIn("3 QuestLog friends also own this game", rendered)
        self.assertIn("Current session: 2h 5m", rendered)
        self.assertNotIn("<t:", rendered)
        self.assertIn("Run duration: 123h 13m", rendered)
        self.assertIn("Return to the Shroud", rendered)
        self.assertIn("Session: 2 · Total: 18", rendered)
        self.assertIn("Current Boss Fighting", rendered)
        self.assertIn("Last Boss Defeated", rendered)
        self.assertIn("Just Picked Up", rendered)
        self.assertIn("Find the Black Cradle Dungeon", rendered)
        self.assertIn("Beat the Black Cradle Dungeon", rendered)
        self.assertIn("game=Enshrouded", rendered)
        self.assertNotIn("76561197976439306", rendered)
        self.assertNotIn("Player", [field["name"] for field in payload["fields"]])
        self.assertNotIn("Game", [field["name"] for field in payload["fields"]])
        self.assertEqual(
            [button["kind"] for button in payload["buttons"]],
            ["steam", "play_together", "questlog"],
        )
        self.assertEqual(payload["action"], "direct")
        self.assertEqual(payload["footer"], "Game Presence - Powered by QuestLog")

    def test_finished_card_reuses_session_field_with_final_duration(self):
        payload = build_game_presence_embed(
            self._user(), "ELDEN RING", 1245620,
            journey={
                "name": "Reforged Return",
                "game_label": "Elden Ring Reforged",
                "url": "https://questlog.casual-heroes.com/soulslike/runs/public-token/",
                "run_duration_sec": 30_000 * 60,
            },
            session_started_at=1_700_000_000,
            session_ended_at=1_700_009_900,
        )
        self.assertIn("finished playing ELDEN RING", payload["title"])
        session = next(field for field in payload["fields"] if field["name"] == "Session Time")
        self.assertEqual(session["value"], "Last session: 2h 45m · Run duration: 500h")

    def test_historical_journey_checkoff_is_shown_as_last_collected_item(self):
        payload = build_game_presence_embed(
            self._user(), "ELDEN RING", 1245620,
            journey={
                "name": "Reforged Return",
                "game_label": "Elden Ring Reforged",
                "url": "https://questlog.casual-heroes.com/soulslike/runs/public-token/",
                "last_item_collected": "Haima",
                "last_item_collected_at": 1_699_999_000,
            },
            session_started_at=1_700_000_000,
            observed_at=1_700_000_600,
        )

        rendered = str(payload)
        self.assertIn("Haima", rendered)
        self.assertIn("Last Item Collected", rendered)
        self.assertNotIn("Just Picked Up", rendered)

    def test_message_link_is_hidden_when_player_disables_messages(self):
        game = SimpleNamespace(
            summary="Build together.",
            game_modes=["Co-operative"],
            cover_url=None,
        )
        payload = build_game_presence_embed(
            self._user(allow_play_together_requests=False), "Enshrouded", 1203620, game,
        )
        self.assertNotIn("play-together/request/42", str(payload))

    def test_zero_friend_count_does_not_claim_friends_own_the_game(self):
        payload = build_game_presence_embed(self._user(), "ELDEN RING", 1245620)
        self.assertNotIn("Friends", [field["name"] for field in payload["fields"]])
        self.assertNotIn("shared by member choice", str(payload))

    def test_singular_friend_count_uses_singular_verb(self):
        payload = build_game_presence_embed(
            self._user(), "ELDEN RING", 1245620, friend_owner_count=1,
        )
        self.assertIn("1 QuestLog friend also owns this game.", str(payload))

    def test_join_request_draft_is_plain_bounded_text(self):
        from app.questlog_web.views_dm import _join_request_draft

        draft = _join_request_draft("  Enshrouded\n@everyone  " + "x" * 200)
        self.assertTrue(draft.startswith("Hey! I saw you're playing Enshrouded @everyone"))
        self.assertTrue(draft.endswith(". Can I join?"))
        self.assertLessEqual(len(draft), 140)

    def test_friend_owner_count_uses_mutual_opted_in_friends_and_cached_library(self):
        from app.questlog_web.steam_presence import _friend_owner_count

        class Rows:
            def __init__(self, rows):
                self.rows = rows

            def fetchall(self):
                return self.rows

        class FakeDb:
            def __init__(self):
                self.calls = 0
                self.statements = []

            def execute(self, statement, _params):
                self.calls += 1
                self.statements.append(str(statement))
                if self.calls == 1:
                    return Rows([(2, "steam-two"), (3, "steam-three")])
                return Rows([(2,)])

        def cached_library(key):
            return [{"app_id": 1203620}] if key == "steamquest_library_steam-three" else []

        db = FakeDb()
        with patch('app.questlog_web.steam_presence.cache.get', side_effect=cached_library):
            count = _friend_owner_count(db, 1, 1203620)

        self.assertEqual(count, 2)
        privacy_query = db.statements[0]
        self.assertIn("reciprocal.follower_id", privacy_query)
        self.assertIn("friend.share_steam_library = 1", privacy_query)
        self.assertIn("friend.is_banned = 0", privacy_query)
        self.assertIn("friend.is_disabled = 0", privacy_query)
        self.assertIn("friend.is_hidden = 0", privacy_query)

    def test_private_message_template_compiles(self):
        self.assertIsNotNone(get_template("questlog_web/messages_thread.html"))

    def test_journey_match_is_active_public_and_scoped_to_steam_game_family(self):
        from app.questlog_web.steam_presence import _active_journey

        class Result:
            def fetchone(self):
                return (
                    7, "err-token", "Reforged Return", "elden_ring", "err",
                    24, 3, "Starscourge Radahn", "Rennala",
                    "Moonveil", 1_700_000_500,
                    "Reach Redmane Castle", "Defeat Radahn",
                    12_345, 1, 1_700_000_590, None,
                )

        class FakeDb:
            def execute(self, statement, params):
                self.statement = str(statement)
                self.params = params
                return Result()

        db = FakeDb()
        journey = _active_journey(db, 42, 1245620, observed_at=1_700_000_600)
        self.assertEqual(journey["name"], "Reforged Return")
        self.assertEqual(journey["game_label"], "Elden Ring Reforged")
        self.assertIn("err-token", journey["url"])
        self.assertEqual(set(db.params["games"]), {"elden_ring", "err"})
        self.assertIn("ended_at IS NULL", db.statement)
        self.assertIn("is_public=1", db.statement)
        self.assertIn("records.updated_at", db.statement)
        self.assertIn("state.updated_at", db.statement)
        self.assertIn("share_current_goal", db.statement)
        self.assertIn("share_next_action", db.statement)
        self.assertEqual(journey["session_deaths"], 3)
        self.assertEqual(journey["total_deaths"], 24)
        self.assertEqual(journey["current_objective"], "Reach Redmane Castle")
        self.assertEqual(journey["up_next"], "Defeat Radahn")
        self.assertEqual(journey["run_duration_sec"], 12_345)

        dd2_db = FakeDb()
        _active_journey(dd2_db, 42, 2054970)
        self.assertEqual(dd2_db.params["games"], ["dragons_dogma_2"])

    def test_journey_session_deaths_expire_after_silent_listener_grace(self):
        from app.questlog_web.steam_presence import _active_journey

        class Result:
            def fetchone(self):
                return (
                    7, "err-token", "Reforged Return", "elden_ring", "err",
                    1940, 4, None, "Godskin Apostle", None, 0,
                    None, None,
                    86_400, 1, 1_700_000_000, None,
                )

        class FakeDb:
            def execute(self, _statement, _params):
                return Result()

        journey = _active_journey(
            FakeDb(), 42, 1245620, observed_at=1_700_000_301,
        )

        self.assertEqual(journey["session_deaths"], 0)
        self.assertEqual(journey["total_deaths"], 1940)

    def test_journey_session_deaths_survive_listener_grace(self):
        from app.questlog_web.steam_presence import _active_journey

        class Result:
            def fetchone(self):
                return (
                    7, "err-token", "Reforged Return", "elden_ring", "err",
                    1940, 4, None, "Godskin Apostle", None, 0,
                    None, None,
                    86_400, 1, 1_700_000_000, None,
                )

        class FakeDb:
            def execute(self, _statement, _params):
                return Result()

        journey = _active_journey(
            FakeDb(), 42, 1245620, observed_at=1_700_000_300,
        )

        self.assertEqual(journey["session_deaths"], 4)

    def test_provider_text_cannot_inject_mentions_or_markdown_links(self):
        payload = build_game_presence_embed(
            self._user(steam_username="@everyone [click](https://evil.example)"),
            "_Game_",
            10,
        )
        rendered = str(payload)
        self.assertNotIn("@everyone", rendered)
        self.assertNotIn("[click]", rendered)
        self.assertIn("\\[click\\]", payload["title"])

    def test_connected_account_never_falls_back_to_numeric_id(self):
        user = self._user(steam_username=None)
        user.discord_id = user.fluxer_id = None
        groups = build_connected_account_groups(user)
        steam = next(item for group in groups for item in group["accounts"] if item["key"] == "steam")
        self.assertEqual(steam["account_label"], "Connected Steam account")
        self.assertNotIn(user.steam_id, steam["account_label"])
