from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.core.cache import cache
from django.template.loader import render_to_string
from django.test import RequestFactory, SimpleTestCase, override_settings

from app.questlog_web import wiki_search


class GlobalWikiSearchTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()
        wiki_search.clear_search_caches()
        self.addCleanup(wiki_search.clear_search_caches)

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

    def test_ffxiv_suggestions_refresh_viewer_filtered_results_without_caching(self):
        request_args = {"q": "Casual", "game": "ffxiv"}
        character = {"label": "Casual Player", "kind": "Character", "url": "/ffxiv/characters/10010/"}
        with (
            patch("app.ffxiv.header_search.catalog_results", return_value=[]) as catalog,
            patch("app.ffxiv.header_search.community_results", side_effect=[[character], []]) as community,
            patch.object(wiki_search, "get_web_user", return_value=SimpleNamespace(id=7)),
        ):
            first = wiki_search.api_wiki_search(self.factory.get("/api/wiki/search/", request_args))
            second = wiki_search.api_wiki_search(self.factory.get("/api/wiki/search/", request_args))

        self.assertContains(first, "Casual Player")
        self.assertNotContains(second, "Casual Player")
        self.assertEqual(first["Cache-Control"], "no-store")
        self.assertEqual(second["Cache-Control"], "no-store")
        self.assertEqual(catalog.call_count, 1)
        self.assertEqual(community.call_count, 2)

    def test_ffxiv_tools_header_and_verified_job_unlock(self):
        html = render_to_string("questlog_web/base_web.html", {"active_page": "ffxiv_tools"})
        self.assertIn('name="game" value="ffxiv"', html)
        self.assertIn("Search FFXIV…", html)
        unlock = {
            "id": 71026, "name": "Strangers in the Wood", "genre": "Beastmaster Quests",
            "verified_job_unlock": {"job": "BST"},
        }
        with (
            patch("app.ffxiv.header_search._item_results", return_value=[
                {"label": "Beastmaster Display Crystal", "kind": "Item", "url": "/ffxiv/items/51273/"},
            ]),
            patch("app.ffxiv.header_search._collection_results", return_value=[]),
            patch("app.ffxiv.quest_directory.browse", return_value={"results": [unlock]}),
            patch("app.ffxiv.quest_directory.catalog", return_value=(
                {}, {71026: ({}, unlock, "beastmaster")}, [], [], {"BST": "Beastmaster"}, {},
            )),
        ):
            rows = wiki_search.search_wikis("Beastmaster", game_id="ffxiv")

        self.assertEqual((rows[0]["type"], rows[0]["url"]), ("Job unlock", "/ffxiv/quests/71026/"))
        self.assertEqual(rows[0]["summary"], "Strangers in the Wood")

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
                return_value=SimpleNamespace(key="err", name="Elden Ring Reforged"),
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
                "features": (),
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
            patch.object(
                wiki_search, "search_wikis_with_status",
                return_value=wiki_search.SearchOutcome(rows, source_count=1),
            ) as search_mock,
            patch.object(wiki_search, "render", return_value=rendered) as render_mock,
        ):
            response = wiki_search.wiki_search_results(request)

        self.assertIs(response, rendered)
        search_mock.assert_called_once_with(
            "shackle", game_id="err",
            limit=wiki_search.FULL_PAGE_LIMIT,
            source_limit=wiki_search.FULL_PAGE_SOURCE_LIMIT,
        )
        self.assertEqual(wiki_search.FULL_PAGE_LIMIT, 200)
        self.assertEqual(wiki_search.FULL_PAGE_SOURCE_LIMIT, 100)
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


class NrftwSearchIndexTests(SimpleTestCase):
    """The NRFTW source must not redo catalogue or media work per request."""

    ITEMS = (
        ("100", "Rusty Sword", "weapon", "A <b>blunt</b> blade."),
        ("101", "Iron Helm", "armor", "Heavy head protection."),
        ("102", "Swift Ring", "ring", "Quickens the wearer."),
    )

    def setUp(self):
        import tempfile
        from pathlib import Path

        wiki_search.clear_search_caches()
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self._override = self.settings(NRFTW_RELEASE_ROOT=str(self.root))
        self._override.enable()
        self.addCleanup(self._override.disable)
        # Datasets are lru_cached by (path, mtime, sha); start clean.
        from app.no_rest_for_the_wicked import releases
        releases._load_dataset_cached.cache_clear()
        self.addCleanup(releases._load_dataset_cached.cache_clear)
        self.addCleanup(wiki_search.clear_search_caches)

    def _write_release(self, release_id, *, media_ids=("100",), revision="rev1"):
        import hashlib
        import json

        datasets_dir = self.root / "releases" / release_id / "datasets"
        datasets_dir.mkdir(parents=True, exist_ok=True)

        def put(filename, payload):
            data = json.dumps(payload).encode("utf-8")
            (datasets_dir / filename).write_bytes(data)
            return {
                "filename": filename,
                "sha256": hashlib.sha256(data).hexdigest(),
                "bytes": len(data),
            }

        items = [{
            "id": item_id,
            "category": category,
            "presentation": {"name": name, "description": description},
        } for item_id, name, category, description in self.ITEMS]
        datasets = {
            "nrftw_items": put("nrftw-catalog.json", {"items": items}),
            "nrftw_media": {
                **put("nrftw-media.json", {
                    "media": [{"item_id": value} for value in media_ids],
                }),
                "revision": revision,
            },
        }
        (self.root / "releases" / release_id / "release.json").write_text(
            json.dumps({
                "release_id": release_id,
                "steam_build_id": "1",
                "datasets": datasets,
            }),
            encoding="utf-8",
        )
        (self.root / "active.json").write_text(
            json.dumps({"release_id": release_id}), encoding="utf-8",
        )

    def test_every_nrftw_link_and_icon_is_a_live_same_origin_route(self):
        from app.test_wiki_search_links import assert_valid_result_link

        self._write_release("r1")
        rows = wiki_search.search_wikis("e", game_id="nrftw", limit=20)

        self.assertTrue(rows)
        for row in rows:
            assert_valid_result_link(self, row)

    def test_search_returns_expected_rows_with_media_only_where_published(self):
        self._write_release("r1", media_ids=("100",))

        rows = wiki_search.search_wikis("sword", game_id="nrftw", limit=5)

        self.assertEqual([row["label"] for row in rows], ["Rusty Sword"])
        self.assertEqual(rows[0]["type"], "Weapon")
        self.assertIn("/nrftw-media/rev1/items/100.png", rows[0]["icon_url"])
        # No-media items must not get an image URL.
        helm = wiki_search.search_wikis("helm", game_id="nrftw", limit=5)
        self.assertEqual(helm[0]["icon_url"], None)

    def test_media_artifact_is_read_once_not_per_item_or_per_request(self):
        from app.no_rest_for_the_wicked import views

        self._write_release("r1")
        with (
            patch.object(
                views, "active_artifact", wraps=views.active_artifact,
            ) as artifact_mock,
            patch.object(
                views, "_present_item", wraps=views._present_item,
            ) as present_mock,
        ):
            for query in ("sword", "helm", "ring", "zzzz-no-match"):
                wiki_search.search_wikis(query, game_id="nrftw", limit=5)

        self.assertEqual(artifact_mock.call_count, 1)
        self.assertEqual(present_mock.call_count, len(self.ITEMS))

    def test_new_release_is_picked_up_without_a_restart(self):
        self._write_release("r1")
        self.assertEqual(
            len(wiki_search.search_wikis("sword", game_id="nrftw")), 1,
        )

        self.ITEMS = self.ITEMS + (
            ("103", "Second Sword", "weapon", "Newer."),
        )
        self._write_release("r2")
        wiki_search.clear_result_cache()  # indexes must rebuild on their own

        labels = [
            row["label"]
            for row in wiki_search.search_wikis("sword", game_id="nrftw")
        ]
        self.assertEqual(sorted(labels), ["Rusty Sword", "Second Sword"])

    def test_no_active_release_returns_nothing_and_is_not_cached(self):
        self.assertEqual(
            wiki_search.search_wikis("sword", game_id="nrftw"), [],
        )
        wiki_search.clear_result_cache()
        self._write_release("r1")
        self.assertEqual(
            len(wiki_search.search_wikis("sword", game_id="nrftw")), 1,
        )

    def test_callers_cannot_mutate_the_shared_index(self):
        self._write_release("r1")
        first = wiki_search.search_wikis("sword", game_id="nrftw")
        first[0]["label"] = "tampered"

        second = wiki_search.search_wikis("sword", game_id="nrftw")

        self.assertEqual(second[0]["label"], "Rusty Sword")


def _row(game_id, label, **extra):
    return {
        "game_id": game_id, "game_label": game_id.title(), "label": label,
        "type": "Weapon", "summary": "", "url": f"/{game_id}/{label}/",
        "icon_url": None, **extra,
    }


class FakeClock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


class SourceIndexReuseTests(SimpleTestCase):
    """Heavy per-source data is parsed/indexed once, not once per request."""

    def setUp(self):
        wiki_search.clear_search_caches()
        self.addCleanup(wiki_search.clear_search_caches)

    def test_elden_ring_regulation_is_loaded_once_per_fingerprint(self):
        regulation = {
            "weapons": {"Moonveil": {"type": "Katana"}},
            "magic": {"Glintstone Pebble": {"type": "Sorcery"}},
            "classes": [{"name": "Wretch"}],
        }
        loader = Mock(side_effect=lambda: dict(regulation))
        fingerprint = Mock(return_value=("v1",))
        with (
            patch(
                "app.questlog_web.soulslike_database_release."
                "_vanilla_builder_regulation", loader,
            ),
            patch(
                "app.questlog_web.views_er_err_catalog.catalog_rows",
                return_value=(),
            ),
            patch.object(wiki_search, "_er_regulation_fingerprint", fingerprint),
        ):
            names = [
                [row["label"] for row in wiki_search.search_wikis(
                    query, game_id="elden_ring", limit=5,
                )]
                for query in ("moon", "pebble", "wretch", "nothing-here")
            ]
            self.assertEqual(loader.call_count, 1)
            fingerprint.return_value = ("v2",)
            wiki_search.clear_result_cache()
            wiki_search.search_wikis("moon", game_id="elden_ring", limit=5)
            self.assertEqual(loader.call_count, 2)

        self.assertEqual(names, [["Moonveil"], ["Glintstone Pebble"], ["Wretch"], []])

    def test_mortal_shell_rows_are_loaded_once_per_fingerprint(self):
        weapons = Mock(return_value=[{"name": "Sunder Blade", "description": "Heavy"}])
        patches = (
            patch(
                "app.mortal_shell_2.mortal_shell_2_reference."
                "weapon_reference_rows", weapons,
            ),
            patch.object(wiki_search, "_ms2_fingerprint", return_value=("v1",)),
        )
        with patches[0], patches[1]:
            for query in ("sunder", "heavy", "zzz"):
                rows = wiki_search.search_wikis(query, game_id="mortal_shell_2")
            self.assertEqual(rows, [])
            first = wiki_search.search_wikis("sunder", game_id="mortal_shell_2")

        self.assertEqual(weapons.call_count, 1)
        self.assertEqual(first[0]["type"], "Weapon")

    def test_mortal_shell_index_rebuilds_when_a_release_is_activated(self):
        weapons = Mock(return_value=[{"name": "Sunder Blade"}])
        releases = "app.mortal_shell_2.mortal_shell_2_releases.active_release"
        reference = "app.mortal_shell_2.mortal_shell_2_reference"
        with (
            patch(f"{reference}.weapon_reference_rows", weapons),
            patch.object(wiki_search, "_stat_fingerprint", return_value=(1, 2)),
            patch(releases, return_value={"release_id": "r1", "manifest_sha256": "a"}),
        ):
            wiki_search.search_wikis("sunder", game_id="mortal_shell_2")
            wiki_search.clear_result_cache()
            wiki_search.search_wikis("sunder", game_id="mortal_shell_2")
            self.assertEqual(weapons.call_count, 1)
            with patch(releases, return_value={"release_id": "r2", "manifest_sha256": "b"}):
                wiki_search.clear_result_cache()
                wiki_search.search_wikis("sunder", game_id="mortal_shell_2")
            self.assertEqual(weapons.call_count, 2)

    def test_remnant_rows_are_indexed_once(self):
        catalog_map = {
            "weapons": [{"id": 1, "name": "Hunting Rifle", "description": "Long gun"}],
            "bosses": [{"id": 2, "name": "Root Horror", "description": "A boss"}],
        }
        catalogs = Mock(return_value=catalog_map)
        with patch("app.remnant_2.catalog.catalogs", catalogs):
            for query in ("rifle", "horror", "zzz"):
                rows = wiki_search.search_wikis(query, game_id="remnant_2")
            boss = wiki_search.search_wikis("horror", game_id="remnant_2")[0]

        self.assertEqual(rows, [])
        self.assertIn("/soulslike/database/remnant-2/bosses/2/", boss["url"])

    def test_enshrouded_cached_haystacks_match_the_original_search(self):
        from app.enshrouded import catalog as enshrouded_catalog

        def reference(data, query, category="", limit=20):
            terms = [term.casefold() for term in query.split() if term]
            if not terms:
                return []
            pools = (
                [(category, data["by_category"].get(category, []))]
                if category in enshrouded_catalog.CATEGORY_META else (
                    (key, data["by_category"].get(key, []))
                    for key in enshrouded_catalog.SEARCH_CATEGORY_ORDER
                )
            )
            results, seen = [], set()
            for bucket, rows in pools:
                for row in rows:
                    identity = (row["kind"], row["stable_id"])
                    if identity in seen:
                        continue
                    haystack = enshrouded_catalog._search_text(row)
                    if all(term in haystack for term in terms):
                        seen.add(identity)
                        results.append({**row, "category_key": bucket})
            results.sort(key=lambda row: (
                0 if row["label"].casefold() == query.casefold() else 1,
                0 if row["label"].casefold().startswith(query.casefold()) else 1,
                row["label"].casefold(),
            ))
            return results[:max(1, min(limit, 50))]

        def record(kind, stable_id, label, **extra):
            return {
                "kind": kind, "stable_id": stable_id, "label": label,
                "source_name": label.replace(" ", ""), **extra,
            }

        data = {"by_category": {
            "weapons": [
                record("item", "1", "Iron Sword", summary="Sharp"),
                record("item", "2", "Sword of Embers", description="Warm"),
                record("item", "1", "Duplicate Iron Sword"),
            ],
            "quests": [record("quest", "q1", "The Sword Hunt", objectives=[
                {"label": "Find", "text": "an iron blade"},
            ])],
            "items": [record("item", "2", "Sword of Embers")],
        }}
        with patch.object(enshrouded_catalog, "catalog", return_value=data):
            enshrouded_catalog._SEARCH_HAYSTACKS = (None, {})
            for query, category in (
                ("sword", ""), ("iron", ""), ("iron blade", ""),
                ("sword", "weapons"), ("embers warm", ""), ("zzz", ""),
            ):
                self.assertEqual(
                    enshrouded_catalog.search(query, category=category),
                    reference(data, query, category),
                    (query, category),
                )
            with patch.object(
                enshrouded_catalog, "_search_text",
                wraps=enshrouded_catalog._search_text,
            ) as text_mock:
                enshrouded_catalog.search("sword")
            # Already built above, so no haystack is rebuilt per request.
            self.assertEqual(text_mock.call_count, 0)

    def test_global_dragons_dogma_search_skips_fuzzy_scan(self):
        source = wiki_search.WikiSource(
            "dragons_dogma_2", "Dragon's Dogma 2", wiki_search._search_dd2,
            global_search=wiki_search._search_dd2_global,
        )
        search_entities = Mock(return_value=(None, []))
        with (
            patch.object(wiki_search, "WIKI_SOURCES", {"dragons_dogma_2": source}),
            patch("app.dragons_dogma_2.game_wiki.search_entities", search_entities),
            patch("app.dragons_dogma_2.game_wiki.wiki_adapter"),
            patch("app.dragons_dogma_2.views._usable_icon_keys", return_value=set()),
        ):
            wiki_search.search_wikis("dragno")  # global
            wiki_search.search_wikis("dragno", game_id="dragons_dogma_2")  # scoped

        calls = [call.kwargs["allow_fuzzy"] for call in search_entities.call_args_list]
        self.assertEqual(calls, [False, True])


class SearchBudgetAndCacheTests(SimpleTestCase):
    def setUp(self):
        wiki_search.clear_search_caches()
        self.addCleanup(wiki_search.clear_search_caches)
        self.clock = FakeClock()
        patcher = patch.object(wiki_search, "_clock", self.clock)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _sources(self, **searches):
        return {
            game_id: wiki_search.WikiSource(game_id, game_id.title(), search)
            for game_id, search in searches.items()
        }

    def test_identical_queries_are_served_from_a_short_lived_cache(self):
        search = Mock(side_effect=lambda game_id, query, limit: [_row(game_id, "Sword")])
        with patch.object(wiki_search, "WIKI_SOURCES", self._sources(one=search)):
            first = wiki_search.search_wikis("sword")
            second = wiki_search.search_wikis("SWORD  ")
            self.assertEqual(search.call_count, 1)
            self.assertEqual(first, second)

            self.clock.advance(wiki_search.RESULT_CACHE_TTL_SECONDS + 1)
            wiki_search.search_wikis("sword")
            self.assertEqual(search.call_count, 2)

    def test_cache_is_keyed_by_scope_and_limit(self):
        search = Mock(side_effect=lambda game_id, query, limit: [_row(game_id, "Sword")])
        sources = self._sources(one=search, two=search)
        with patch.object(wiki_search, "WIKI_SOURCES", sources):
            wiki_search.search_wikis("sword")
            wiki_search.search_wikis("sword", game_id="one")
            wiki_search.search_wikis("sword", game_id="two")
            wiki_search.search_wikis("sword", limit=3)
        self.assertEqual(search.call_count, 2 + 1 + 1 + 2)

    def test_cache_size_is_bounded(self):
        search = lambda game_id, query, limit: []
        with (
            patch.object(wiki_search, "WIKI_SOURCES", self._sources(one=search)),
            patch.object(wiki_search, "RESULT_CACHE_MAX_ENTRIES", 5),
        ):
            for index in range(20):
                wiki_search.search_wikis(f"query {index}")
        self.assertLessEqual(len(wiki_search._RESULT_CACHE), 5)

    def test_callers_cannot_poison_cached_results(self):
        search = lambda game_id, query, limit: [_row(game_id, "Sword")]
        with patch.object(wiki_search, "WIKI_SOURCES", self._sources(one=search)):
            wiki_search.search_wikis("sword")[0]["label"] = "tampered"
            self.assertEqual(wiki_search.search_wikis("sword")[0]["label"], "Sword")

    def test_degraded_results_are_not_cached_and_report_failures(self):
        calls = {"down": 0}

        def down(game_id, query, limit):
            calls["down"] += 1
            raise RuntimeError("boom")

        up = lambda game_id, query, limit: [_row(game_id, "Sword")]
        sources = self._sources(down=down, up=up)
        with (
            patch.object(wiki_search, "WIKI_SOURCES", sources),
            self.assertLogs(wiki_search.logger, level="WARNING"),
        ):
            outcome = wiki_search.search_wikis_with_status("sword")
            wiki_search.search_wikis_with_status("sword")

        self.assertEqual(outcome.failed, ("down",))
        self.assertTrue(outcome.degraded)
        self.assertFalse(outcome.all_failed)
        self.assertEqual(calls["down"], 2)  # retried, not cached

    def test_every_source_failing_is_reported_without_raising(self):
        def down(game_id, query, limit):
            raise RuntimeError("boom")

        with (
            patch.object(wiki_search, "WIKI_SOURCES", self._sources(a=down, b=down)),
            self.assertLogs(wiki_search.logger, level="WARNING"),
        ):
            outcome = wiki_search.search_wikis_with_status("sword")
            response = wiki_search.api_wiki_search(
                RequestFactory().get("/api/wiki/search/", {"q": "sword"})
            )

        self.assertEqual(outcome.results, [])
        self.assertTrue(outcome.all_failed)
        self.assertEqual(response.status_code, 200)

    def test_global_search_stops_starting_sources_after_the_budget(self):
        def slow(game_id, query, limit):
            self.clock.advance(wiki_search.GLOBAL_BUDGET_SECONDS + 1)
            return [_row(game_id, "Sword")]

        later = Mock(return_value=[_row("later", "Sword")])
        sources = self._sources(slow=slow, later=later)
        with (
            patch.object(wiki_search, "WIKI_SOURCES", sources),
            self.assertLogs(wiki_search.logger, level="WARNING"),
        ):
            outcome = wiki_search.search_wikis_with_status("sword")

        later.assert_not_called()
        self.assertEqual(outcome.skipped, ("later",))
        self.assertEqual([row["game_id"] for row in outcome.results], ["slow"])

    def test_scoped_search_ignores_the_global_budget(self):
        def slow(game_id, query, limit):
            self.clock.advance(wiki_search.GLOBAL_BUDGET_SECONDS + 1)
            return [_row(game_id, "Sword")]

        with patch.object(wiki_search, "WIKI_SOURCES", self._sources(slow=slow)):
            outcome = wiki_search.search_wikis_with_status("sword", game_id="slow")

        self.assertFalse(outcome.degraded)
        self.assertEqual(len(outcome.results), 1)

    def test_global_search_uses_the_cheaper_global_variant_when_present(self):
        scoped = Mock(return_value=[_row("one", "Scoped")])
        global_ = Mock(return_value=[_row("one", "Global")])
        sources = {"one": wiki_search.WikiSource("one", "One", scoped, global_)}
        with patch.object(wiki_search, "WIKI_SOURCES", sources):
            global_rows = wiki_search.search_wikis("x1")
            scoped_rows = wiki_search.search_wikis("x1", game_id="one")

        self.assertEqual(global_rows[0]["label"], "Global")
        self.assertEqual(scoped_rows[0]["label"], "Scoped")


@override_settings(CACHES={"default": {
    "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
    "LOCATION": "wiki-search-rate-limit-tests",
}})
class WikiSearchRateLimitTests(SimpleTestCase):
    def setUp(self):
        cache.clear()
        wiki_search.clear_search_caches()
        self.addCleanup(cache.clear)
        self.addCleanup(wiki_search.clear_search_caches)
        self.factory = RequestFactory()
        sources = {"one": wiki_search.WikiSource(
            "one", "One", lambda game_id, query, limit: [],
        )}
        patcher = patch.object(wiki_search, "WIKI_SOURCES", sources)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _api(self, ip="203.0.113.7"):
        return wiki_search.api_wiki_search(self.factory.get(
            "/api/wiki/search/", {"q": "sword"}, HTTP_X_QUESTLOG_CLIENT_IP=ip,
        ))

    def test_api_returns_429_with_retry_after_when_the_rate_is_exceeded(self):
        allowed = int(wiki_search.API_RATE.split("/")[0])
        statuses = [self._api().status_code for _ in range(allowed + 1)]

        self.assertEqual(statuses[:allowed], [200] * allowed)
        self.assertEqual(statuses[allowed], 429)
        response = self._api()
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response["Retry-After"], "60")
        self.assertIn(b"Too many searches", response.content)
        self.assertEqual(self._api(ip="198.51.100.9").status_code, 200)

    def test_throttled_page_requests_skip_user_context_and_rendering(self):
        allowed = int(wiki_search.PAGE_RATE.split("/")[0])
        request = lambda: self.factory.get(
            "/wiki/search/", {"q": "sword"},
            HTTP_X_QUESTLOG_CLIENT_IP="203.0.113.8",
        )
        with patch.object(
            wiki_search, "_render_wiki_search_results",
            return_value=SimpleNamespace(status_code=200),
        ) as render_mock:
            for _ in range(allowed):
                wiki_search.wiki_search_results(request())
            self.assertEqual(render_mock.call_count, allowed)
            response = wiki_search.wiki_search_results(request())

        self.assertEqual(render_mock.call_count, allowed)
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response["Retry-After"], "60")

    def test_full_page_notes_when_results_were_capped(self):
        from django.core.paginator import Paginator
        from django.template.loader import get_template

        page = Paginator([_row("one", "Sword")], 30).get_page(1)
        body = get_template("questlog_web/wiki_search_results.html").render({
            "active_page": "wiki_search",
            "wiki_search_query": "sword",
            "search_scope_label": "All QuestLog wikis",
            "search_results": page,
            "search_result_count": 200,
            "search_result_capped": True,
            "search_result_cap": 200,
        })

        self.assertIn("Showing the top 200 matching records", body)


def _dd2_sqlite_session():
    """In-memory stand-in for the Dragon's Dogma 2 wiki tables."""
    import contextlib
    import json as json_module

    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    engine = create_engine(
        "sqlite://", poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    with engine.begin() as connection:
        connection.execute(text("""
            CREATE TABLE sl_wiki_releases (
                id INTEGER PRIMARY KEY, game_id TEXT, steam_build_id TEXT,
                release_id TEXT, schema_version TEXT, manifest_sha256 TEXT,
                import_receipt_json TEXT, activated_at TEXT, status TEXT)
        """))
        connection.execute(text("""
            CREATE TABLE sl_wiki_entities (
                release_row_id INTEGER, stable_id TEXT, route_key TEXT,
                entity_type TEXT, canonical_label TEXT, safe_label TEXT,
                content_scope TEXT, icon_stable_id TEXT, spoiler_hidden INTEGER,
                payload_json TEXT, search_text TEXT, is_public INTEGER)
        """))
        connection.execute(text("""
            INSERT INTO sl_wiki_releases VALUES
            (1, 'dragons_dogma_2', 'b', 'r', '1', 'sha', '{}', '2026-01-01', 'active')
        """))
        for number, (label, safe, hidden) in enumerate((
            ("Pawn", "", 0),
            ("Pawns Guild", "", 0),
            ("Secret Drake", "Undiscovered entry", 1),
        )):
            connection.execute(text("""
                INSERT INTO sl_wiki_entities VALUES
                (1, :sid, :rk, 'npc', :label, :safe, 'base', NULL, :hidden,
                 :payload, :search, 1)
            """), {
                "sid": f"s{number}", "rk": f"k{number}", "label": label,
                "safe": safe, "hidden": hidden,
                "payload": json_module.dumps({"name": label}),
                "search": label.casefold(),
            })
    factory = sessionmaker(bind=engine)

    @contextlib.contextmanager
    def session():
        db = factory()
        try:
            yield db
        finally:
            db.close()

    return session


class Dd2SearchEntitiesTests(SimpleTestCase):
    def setUp(self):
        # Importing the catalogue registers the real adapter; do it before
        # patching the registry or the first import would see a duplicate.
        import app.dragons_dogma_2.catalog  # noqa: F401
        from app.dragons_dogma_2 import game_wiki

        adapter = game_wiki.WikiGameAdapter(
            "dragons_dogma_2", "Dragon's Dogma 2", "dragons-dogma-2", "", ("npc",),
            (), lambda value, reveal: value,
        )
        for context in (
            patch.dict(game_wiki._ADAPTERS, {"dragons_dogma_2": adapter}),
            patch.object(game_wiki, "get_db_session", _dd2_sqlite_session()),
        ):
            context.start()
            self.addCleanup(context.stop)
        self.game_wiki = game_wiki

    def _labels(self, query, **kwargs):
        _release, rows = self.game_wiki.search_entities(
            "dragons_dogma_2", query, **kwargs,
        )
        return [row["label"] for row in rows]

    def test_exact_substring_matches_do_not_need_the_fuzzy_scan(self):
        self.assertEqual(self._labels("pawn", allow_fuzzy=False), ["Pawn", "Pawns Guild"])

    def test_typo_is_only_recovered_when_fuzzy_is_allowed(self):
        self.assertEqual(self._labels("pwan", allow_fuzzy=True), ["Pawn"])
        self.assertEqual(self._labels("pwan", allow_fuzzy=False), [])

    def test_fuzzy_results_carry_the_full_projected_record(self):
        _release, rows = self.game_wiki.search_entities(
            "dragons_dogma_2", "pwan",
        )

        self.assertEqual(rows[0]["payload"], {"name": "Pawn"})
        self.assertEqual(rows[0]["route_key"], "k0")


class Dd2GlobalSearchConcealmentTests(Dd2SearchEntitiesTests):
    """The header search must not reveal spoiler-hidden DD2 records."""

    def setUp(self):
        super().setUp()
        wiki_search.clear_search_caches()
        self.addCleanup(wiki_search.clear_search_caches)
        patcher = patch(
            "app.dragons_dogma_2.views._usable_icon_keys", return_value=set(),
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        source = wiki_search.WikiSource(
            "dragons_dogma_2", "Dragon's Dogma 2", wiki_search._search_dd2,
            global_search=wiki_search._search_dd2_global,
        )
        context = patch.object(
            wiki_search, "WIKI_SOURCES", {"dragons_dogma_2": source},
        )
        context.start()
        self.addCleanup(context.stop)

    def _global_labels(self, query, **kwargs):
        return [
            row["label"] for row in wiki_search.search_wikis(query, **kwargs)
        ]

    def test_control_the_database_search_can_see_the_hidden_row(self):
        # Guards the tests below against passing vacuously.
        self.assertEqual(
            self._labels("secret", reveal=True), ["Secret Drake"],
        )
        self.assertEqual(
            self._labels("undiscovered", reveal=False), ["Undiscovered entry"],
        )

    def test_hidden_record_is_not_found_by_label_or_placeholder(self):
        for query in ("secret", "drake", "undiscovered", "entry"):
            for kwargs in ({}, {"game_id": "dragons_dogma_2"}):
                with self.subTest(query=query, scope=bool(kwargs)):
                    wiki_search.clear_result_cache()
                    labels = self._global_labels(query, **kwargs)
                    self.assertNotIn("Secret Drake", labels)
                    self.assertNotIn("Undiscovered entry", labels)

    def test_public_records_are_still_found(self):
        self.assertEqual(self._global_labels("pawn"), ["Pawn", "Pawns Guild"])

    def test_search_never_asks_for_revealed_records(self):
        with patch.object(
            self.game_wiki, "search_entities", wraps=self.game_wiki.search_entities,
        ) as search_entities:
            self._global_labels("pawn")
            self._global_labels("pawn", game_id="dragons_dogma_2")

        self.assertEqual(
            [call.kwargs["reveal"] for call in search_entities.call_args_list],
            [False, False],
        )

    def test_results_expose_no_internal_scope_tags(self):
        rows = wiki_search.search_wikis("pawn")

        self.assertEqual({row["summary"] for row in rows}, {""})

    def test_unconfirmed_and_rejected_records_are_skipped(self):
        def entity(entity_type, label, **payload):
            return {
                "entity_type": entity_type, "route_key": label.casefold(),
                "label": label, "payload": payload, "is_concealed": False,
                "icon_stable_id": None,
            }

        rows = [
            entity("weapon", "Real Blade", content_scope="confirmed"),
            entity("weapon", "Leaked Blade",
                   content_scope="preloaded_end_catalog_unconfirmed"),
            entity("skill", "Real Skill"),
            entity("skill", "Rejected Skill"),
            entity("npc", "Hidden", ),
        ]
        rows[-1]["is_concealed"] = True
        with (
            patch.object(
                self.game_wiki, "search_entities", return_value=(None, rows),
            ),
            patch(
                "app.dragons_dogma_2.catalog.dd2_skill_is_public",
                side_effect=lambda payload, label="": label != "Rejected Skill",
            ),
        ):
            labels = self._global_labels("blade skill hidden")

        self.assertEqual(sorted(labels), ["Real Blade", "Real Skill"])

    def test_enemy_rows_use_the_site_monster_filter_only_when_present(self):
        enemy = {
            "entity_type": "enemy", "route_key": "goblin", "label": "Goblin",
            "payload": {}, "is_concealed": False, "icon_stable_id": None,
        }
        npc = {**enemy, "entity_type": "npc", "route_key": "pawn", "label": "Pawn"}
        monster_filter = Mock(side_effect=lambda rows, boss_index=None: [])
        with (
            patch.object(
                self.game_wiki, "search_entities",
                side_effect=[(None, [enemy, npc]), (None, [npc])],
            ),
            patch(
                "app.dragons_dogma_2.views._dd2_monster_only_rows", monster_filter,
            ),
        ):
            self.assertEqual(self._global_labels("goblin"), [])
            wiki_search.clear_result_cache()
            self.assertEqual(self._global_labels("pawn"), ["Pawn"])

        # Called for the enemy-bearing batch, skipped (no DB work) otherwise.
        self.assertEqual(monster_filter.call_count, 1)


class SearchHardeningTests(SimpleTestCase):
    def setUp(self):
        wiki_search.clear_search_caches()
        self.addCleanup(wiki_search.clear_search_caches)
        self.factory = RequestFactory()

    def _source(self, rows):
        return {"one": wiki_search.WikiSource(
            "one", "One", lambda game_id, query, limit: list(rows),
        )}

    def _result(self, **overrides):
        source = wiki_search.WikiSource("one", "One", Mock())
        fields = {"label": "Sword", "kind": "weapon", "url": "/one/sword/"}
        fields.update(overrides)
        return wiki_search._result(source, **fields)

    def test_only_same_origin_paths_are_emitted(self):
        for bad in (
            "//evil.example/x", "https://evil.example/x", "javascript:alert(1)",
            "/ok\\evil", "/line\nbreak", "relative/path", "",
        ):
            with self.subTest(url=bad):
                self.assertEqual(self._result(url=bad)["url"], "")
        for bad in ("//cdn.example/a.png", "https://cdn.example/a.png", "data:x"):
            with self.subTest(icon=bad):
                self.assertIsNone(self._result(icon_url=bad)["icon_url"])
        row = self._result(icon_url="/media/a.png?v=1")
        self.assertEqual(row["url"], "/one/sword/")
        self.assertEqual(row["icon_url"], "/media/a.png?v=1")

    def test_rows_without_a_safe_url_are_never_returned(self):
        rows = [
            self._result(label="Bad Sword", url="https://evil.example/"),
            self._result(label="Good Sword"),
        ]
        with patch.object(wiki_search, "WIKI_SOURCES", self._source(rows)):
            labels = [r["label"] for r in wiki_search.search_wikis("sword")]

        self.assertEqual(labels, ["Good Sword"])

    def test_control_character_queries_are_rejected(self):
        self.assertEqual(wiki_search._normalize_query("\x00\x07\u200b"), "")
        self.assertEqual(wiki_search._normalize_query("sw\x00ord  now"), "sw ord now")
        for query in ("\x00\x00\x00", "\x07\x08", "\u200b\u200b"):
            with self.subTest(query=query):
                response = wiki_search.api_wiki_search(
                    self.factory.get("/api/wiki/search/", {"q": query})
                )
                self.assertEqual(response.status_code, 400)

    def test_long_text_is_cut_at_a_word_boundary_with_an_ellipsis(self):
        self.assertEqual(wiki_search._summary("alpha beta gamma delta", 12), "alpha beta\u2026")
        self.assertEqual(wiki_search._summary("alpha beta", 12), "alpha beta")
        self.assertEqual(wiki_search._summary("a" * 30, 10), "a" * 9 + "\u2026")
        self.assertLessEqual(len(wiki_search._summary("word " * 100)), 180)
        self.assertNotIn(" \u2026", wiki_search._summary("alpha, beta, gamma", 9))

    def test_entity_kinds_use_player_facing_labels(self):
        self.assertEqual(self._result(kind="npc")["type"], "NPC")
        self.assertEqual(self._result(kind="npcs")["type"], "NPC")
        self.assertEqual(self._result(kind="goods")["type"], "Item")
        self.assertEqual(self._result(kind="good")["type"], "Item")
        self.assertEqual(self._result(kind="pawn_inclination")["type"], "pawn inclination")

    def test_developer_goods_are_not_searchable(self):
        from app.questlog_web import views_er_err_catalog as catalog

        rows = [
            {"name": "[DEV] Test Item", "route_key": "dev-test", "kind": "Item"},
            {"name": "Real Item", "route_key": "real", "kind": "Item"},
        ]
        with (
            patch(
                "app.questlog_web.soulslike_database_release._vanilla_builder_regulation",
                return_value={},
            ),
            patch.object(
                catalog, "catalog_rows",
                side_effect=lambda game, kind: rows if kind == "goods" else (),
            ),
            patch(
                "app.questlog_web.er_err_site_release.item_icon_url",
                return_value=None,
            ),
            patch.object(wiki_search, "_er_regulation_fingerprint", return_value=("t",)),
        ):
            labels = [r["label"] for r in wiki_search.search_wikis(
                "item", game_id="elden_ring",
            )]

        self.assertEqual(labels, ["Real Item"])

    def test_api_flags_when_every_wiki_failed_or_only_some(self):
        def down(game_id, query, limit):
            raise RuntimeError("boom")

        up = lambda game_id, query, limit: [self._result(label="Sword")]
        make = lambda **searches: {
            key: wiki_search.WikiSource(key, key.title(), fn)
            for key, fn in searches.items()
        }
        cases = (
            (make(a=up), False, False, "private, max-age=60"),
            (make(a=up, b=down), False, True, "no-store"),
            (make(a=down, b=down), True, False, "no-store"),
        )
        for sources, unavailable, partial, cache_control in cases:
            with self.subTest(unavailable=unavailable, partial=partial):
                wiki_search.clear_result_cache()
                with (
                    patch.object(wiki_search, "WIKI_SOURCES", sources),
                    self.assertLogs(wiki_search.logger, level="WARNING") if (
                        unavailable or partial
                    ) else patch.object(wiki_search, "logger"),
                ):
                    response = wiki_search.api_wiki_search(
                        self.factory.get("/api/wiki/search/", {"q": "sword"})
                    )
                import json

                payload = json.loads(response.content)
                self.assertEqual(payload["unavailable"], unavailable)
                self.assertEqual(payload["partial"], partial)
                self.assertEqual(response["Cache-Control"], cache_control)

    def test_full_page_tells_the_user_when_search_is_unavailable(self):
        from django.core.paginator import Paginator
        from django.template.loader import get_template

        render = lambda **extra: get_template(
            "questlog_web/wiki_search_results.html"
        ).render({
            "active_page": "wiki_search",
            "wiki_search_query": "sword",
            "search_scope_label": "All QuestLog wikis",
            "search_results": Paginator([], 30).get_page(1),
            "search_result_count": 0,
            **extra,
        })

        down = render(search_unavailable=True)
        self.assertIn("temporarily unavailable", down)
        self.assertNotIn("No wiki records matched", down)  # not "no results"
        self.assertIn("may be incomplete", render(search_partial=True))
        self.assertIn("No wiki records matched", render())

    def test_header_markup_and_script_cover_accessibility_and_races(self):
        root = Path(__file__).resolve().parent / "questlog_web/templates/questlog_web"
        base = (root / "base_web.html").read_text(encoding="utf-8")
        results = (root / "wiki_search_results.html").read_text(encoding="utf-8")

        # No-JS Enter keeps the game scope.
        self.assertIn('<input type="hidden" name="game" value="{{ ql_wiki_game }}">', base)
        # Combobox semantics and a polite live region.
        self.assertIn('role="combobox" aria-haspopup="listbox"', base)
        self.assertIn('id="ql-global-wiki-status"', base)
        self.assertIn('aria-live="polite"', base)
        # Closing: Tab, blur, and abort of in-flight work when cleared.
        self.assertIn("event.key === 'Tab'", base)
        self.assertIn("addEventListener('focusout'", base)
        close_body = base[base.index("function closeResults()"):]
        close_body = close_body[:close_body.index("function openResults()")]
        self.assertIn("controller.abort()", close_body)
        self.assertIn("window.clearTimeout(timer)", close_body)
        # Image failures that settle before the listener is attached.
        self.assertIn("image.complete && image.naturalWidth === 0", base)
        self.assertIn("image.complete && image.naturalWidth === 0", results)
        # The API's failure flags reach the UI.
        self.assertIn("payload.unavailable", base)
        self.assertIn("payload.partial", base)
