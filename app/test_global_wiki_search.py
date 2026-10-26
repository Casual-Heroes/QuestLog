from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.test import RequestFactory, SimpleTestCase

from app.questlog_web import wiki_search


class GlobalWikiSearchTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def test_search_requires_two_characters(self):
        response = wiki_search.api_wiki_search(
            self.factory.get("/api/wiki/search/", {"q": "a"})
        )

        self.assertEqual(response.status_code, 400)

    def test_search_rejects_unknown_game_scope(self):
        response = wiki_search.api_wiki_search(
            self.factory.get(
                "/api/wiki/search/", {"q": "sword", "game": "unknown"},
            )
        )

        self.assertEqual(response.status_code, 400)

    def test_scoped_search_never_falls_back_to_another_game(self):
        err_search = lambda game_id, query, limit: [{
            "game_id": game_id,
            "game_label": "Elden Ring Reforged",
            "label": "Test Sword",
            "type": "Weapon",
            "summary": "",
            "url": "/soulslike/database/elden-ring-reforged/goods/test-sword/",
            "icon_url": None,
        }]
        other_search = Mock(return_value=[])
        sources = {
            "err": wiki_search.WikiSource(
                "err", "Elden Ring Reforged", err_search,
            ),
            "other": wiki_search.WikiSource(
                "other", "Other", other_search,
            ),
        }

        with patch.object(wiki_search, "WIKI_SOURCES", sources):
            response = wiki_search.api_wiki_search(
                self.factory.get(
                    "/api/wiki/search/",
                    {"q": "sword", "game": "err", "limit": "12"},
                )
            )

        self.assertEqual(response.status_code, 200)
        self.assertNotIn(b'"game_id": "other"', response.content)
        other_search.assert_not_called()

    def test_global_search_labels_each_result_with_its_game(self):
        def result_for(label):
            return lambda game_id, query, limit: [{
                "game_id": game_id,
                "game_label": label,
                "label": f"{label} Sword",
                "type": "Weapon",
                "summary": "",
                "url": f"/{game_id}/sword/",
                "icon_url": None,
            }]

        sources = {
            "one": wiki_search.WikiSource("one", "Game One", result_for("Game One")),
            "two": wiki_search.WikiSource("two", "Game Two", result_for("Game Two")),
        }
        with patch.object(wiki_search, "WIKI_SOURCES", sources):
            response = wiki_search.api_wiki_search(
                self.factory.get("/api/wiki/search/", {"q": "sword"})
            )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '"scope": "all"')
        self.assertContains(response, '"game_label": "Game One"')
        self.assertContains(response, '"game_label": "Game Two"')

    def test_unavailable_source_does_not_break_other_global_results(self):
        def unavailable(game_id, query, limit):
            raise RuntimeError("catalog unavailable")

        def available(game_id, query, limit):
            return [{
                "game_id": game_id,
                "game_label": "Available Game",
                "label": "Available Sword",
                "type": "Weapon",
                "summary": "",
                "url": "/available/sword/",
                "icon_url": None,
            }]

        sources = {
            "down": wiki_search.WikiSource("down", "Down", unavailable),
            "up": wiki_search.WikiSource("up", "Available Game", available),
        }
        with (
            patch.object(wiki_search, "WIKI_SOURCES", sources),
            self.assertLogs(wiki_search.logger, level="WARNING"),
        ):
            response = wiki_search.api_wiki_search(
                self.factory.get("/api/wiki/search/", {"q": "sword"})
            )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '"label": "Available Sword"')

    def test_game_home_provides_locked_search_scope(self):
        request = SimpleNamespace(web_user=None)
        rendered = SimpleNamespace(status_code=200)
        with (
            patch(
                "app.questlog_web.soulslike_games.get_soulslike_game",
                return_value={"key": "err"},
            ),
            patch(
                "app.questlog_web.views_pages._load_soulslike_stats",
                return_value={},
            ),
            patch(
                "app.questlog_web.views_pages.render", return_value=rendered,
            ) as render_mock,
        ):
            from app.questlog_web.views_pages import render_soulslike_live_game

            response = render_soulslike_live_game(request, "err", page={
                "active_page": "soulslike_err",
                "mode": "err",
                "eyebrow": "Elden Ring Reforged",
                "builder_enabled": True,
            })

        self.assertIs(response, rendered)
        context = render_mock.call_args.args[2]
        self.assertEqual(context["wiki_search_game"], "err")
        self.assertEqual(context["wiki_search_game_label"], "Elden Ring Reforged")

    def test_er_goods_search_uses_verified_same_origin_icon(self):
        goods = ({
            "name": "Margit's Shackle",
            "kind": "Usable item",
            "description": "Briefly binds Margit.",
            "route_key": "goods-2140-margits-shackle",
            "icon_category": "item",
        },)
        with (
            patch(
                "app.questlog_web.soulslike_database_release._err_builder_regulation",
                return_value={},
            ),
            patch(
                "app.questlog_web.views_er_err_catalog.catalog_rows",
                side_effect=lambda game, kind: goods if kind == "goods" else (),
            ),
            patch(
                "app.questlog_web.views_er_err_catalog.catalog_detail_url",
                return_value="/soulslike/database/elden-ring-reforged/goods/shackle/",
            ),
            patch(
                "app.questlog_web.er_err_site_release.item_icon_url",
                return_value="/api/soulslike/site-media/err/icons/item/shackle.webp/",
            ),
        ):
            rows = wiki_search.search_wikis(
                "shackle", game_id="err", limit=5,
            )

        self.assertEqual(len(rows), 1)
        self.assertEqual(
            rows[0]["icon_url"],
            "/api/soulslike/site-media/err/icons/item/shackle.webp/",
        )

    def test_full_results_page_keeps_game_scope_and_paginates(self):
        request = self.factory.get(
            "/wiki/search/", {"q": "shackle", "game": "err"},
        )
        request.web_user = False
        rows = [{
            "game_id": "err",
            "game_label": "Elden Ring Reforged",
            "label": f"Shackle {index}",
            "type": "Item",
            "summary": "A matching record.",
            "url": f"/err/shackle-{index}/",
            "icon_url": f"/media/shackle-{index}.webp",
        } for index in range(35)]
        rendered = SimpleNamespace(status_code=200)
        with (
            patch.object(wiki_search, "search_wikis", return_value=rows) as search_mock,
            patch.object(wiki_search, "render", return_value=rendered) as render_mock,
        ):
            response = wiki_search.wiki_search_results(request)

        self.assertIs(response, rendered)
        search_mock.assert_called_once_with(
            "shackle", game_id="err", limit=2000, source_limit=500,
        )
        context = render_mock.call_args.args[2]
        self.assertEqual(context["wiki_search_game"], "err")
        self.assertEqual(context["search_result_count"], 35)
        self.assertEqual(len(context["search_results"]), 30)
        self.assertTrue(context["search_results"].has_next())

    def test_internal_underscores_never_reach_display_fields(self):
        source = wiki_search.WikiSource("dd2", "Dragon's Dogma 2", Mock())

        result = wiki_search._result(
            source,
            label="base_record",
            kind="non_player_character",
            summary="base_or_runtime",
            url="/wiki/base-record/",
        )

        self.assertEqual(result["label"], "base record")
        self.assertEqual(result["type"], "non player character")
        self.assertEqual(result["summary"], "base or runtime")
        self.assertNotIn("_", " ".join((
            result["label"], result["type"], result["summary"],
        )))

    def test_full_result_image_hides_fallback_until_load_failure(self):
        from django.core.paginator import Paginator
        from django.template.loader import get_template

        page = Paginator([{
            "game_id": "dragons_dogma_2",
            "game_label": "Dragon's Dogma 2",
            "label": "Dragon's Dogma",
            "type": "Weapon",
            "summary": "Base catalog",
            "url": "/wiki/weapon/",
            "icon_url": "/wiki/weapon.webp",
        }], 30).get_page(1)
        body = get_template("questlog_web/wiki_search_results.html").render({
            "active_page": "wiki_search",
            "wiki_search_query": "dragon",
            "search_scope_label": "All QuestLog wikis",
            "search_results": page,
            "search_result_count": 1,
        })

        self.assertIn('ql-wiki-image-fallback hidden', body)
        self.assertIn('class="ql-wiki-result-image', body)
        self.assertIn("image.previousElementSibling?.classList.remove('hidden')", body)
