"""Every link the global wiki search emits must reach a real page.

The checks are deliberately independent of how the rows were built: they
resolve each URL against the real URLconf and, for database ``?category=``
links, compare the key with the categories the database page really accepts
(anything else silently falls back to the overview page).
"""

from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlsplit

from django.test import SimpleTestCase
from django.urls import Resolver404, resolve, reverse

from app.questlog_web import wiki_search


_ER_CATEGORIES = frozenset({
    "overview", "weapons", "affinities", "armor", "talismans", "spells",
    "ashes", "classes", "spirits", "tears", "locations", "goods", "items",
    "npcs", "quests", "bosses", "patches",
})
_ERR_ONLY_CATEGORIES = frozenset({
    "difficulty", "enkindling", "fortunes", "curios", "runeforging",
})
# soulslike_database() keeps these as inline tuples/sets; keep in sync with it.
ALLOWED_DATABASE_CATEGORIES = {
    "elden-ring": _ER_CATEGORIES,
    "elden-ring-reforged": _ER_CATEGORIES | _ERR_ONLY_CATEGORIES,
    "mortal-shell-2": frozenset({
        "overview", "weapons", "shells", "tarstones", "bosses", "patches",
    }),
}


def allowed_categories(slug):
    if slug == "remnant-2":
        from app.remnant_2.catalog import CATEGORIES

        return frozenset({"overview", "patches", *CATEGORIES})
    return ALLOWED_DATABASE_CATEGORIES.get(slug)


def assert_valid_result_link(case, row):
    """Fail unless ``row['url']`` (and icon) are same-origin, live routes."""
    case.assertTrue(row.get("url"), f"missing url: {row}")
    for field in ("url", "icon_url"):
        value = row.get(field)
        if not value:
            continue
        parts = urlsplit(value)
        case.assertTrue(
            value.startswith("/") and not value.startswith("//"),
            f"{field} is not a same-origin path: {value}",
        )
        case.assertEqual((parts.scheme, parts.netloc), ("", ""), value)
    parts = urlsplit(row["url"])
    try:
        resolve(parts.path)
    except Resolver404:
        case.fail(f"{row['game_id']}: {row['url']} does not resolve")

    segments = [part for part in parts.path.split("/") if part]
    if segments[:2] == ["soulslike", "database"] and len(segments) == 3:
        allowed = allowed_categories(segments[2])
        category = (parse_qs(parts.query).get("category") or [""])[0]
        if allowed is not None and category:
            case.assertIn(
                category, allowed,
                f"{row['url']}: the database page ignores this category "
                "and shows the overview instead",
            )


def _all_rows(game_id, query="a"):
    return wiki_search.search_wikis(query, game_id=game_id, limit=50)


class EldenRingLinkTests(SimpleTestCase):
    REGULATION = {
        "weapons": {"Alpha Blade": {"type": "Katana"}},
        "armor": {"Alpha Helm": {"type": "Helm"}},
        "talismans": {"Alpha Charm": {"type": "Talisman"}},
        "magic": {"Alpha Pebble": {"type": "Sorcery"}},
        "spirit_ashes": {"Alpha Wolf": {"type": "Spirit"}},
        "crystal_tears": {"Alpha Tear": {"type": "Tear"}},
        "classes": [{"name": "Alpha Class"}],
    }
    EXPECTED_CATEGORY = {
        "Alpha Blade": "weapons", "Alpha Helm": "armor",
        "Alpha Charm": "talismans", "Alpha Pebble": "spells",
        "Alpha Wolf": "spirits", "Alpha Tear": "tears",
        "Alpha Class": "classes",
    }

    def setUp(self):
        wiki_search.clear_search_caches()
        self.addCleanup(wiki_search.clear_search_caches)

    def _rows(self, game_id):
        from app.questlog_web import views_er_err_catalog as catalog

        loader_name = (
            "_err_builder_regulation" if game_id == "err"
            else "_vanilla_builder_regulation"
        )
        catalog_rows = lambda game, entity_type: [{
            "name": f"Alpha {entity_type}", "route_key": f"alpha-{entity_type}",
            "kind": "Key item", "description": "",
        }, {"name": "Alpha Broken", "route_key": "", "kind": "x"}]
        with (
            patch(
                f"app.questlog_web.soulslike_database_release.{loader_name}",
                return_value=self.REGULATION,
            ),
            patch.object(catalog, "catalog_rows", catalog_rows),
            patch(
                "app.questlog_web.er_err_site_release.item_icon_url",
                return_value=None,
            ),
            patch.object(
                wiki_search, "_er_regulation_fingerprint", return_value=("t",),
            ),
        ):
            return _all_rows(game_id)

    def test_every_link_resolves_for_elden_ring_and_reforged(self):
        for game_id in ("elden_ring", "err"):
            with self.subTest(game=game_id):
                wiki_search.clear_search_caches()
                rows = self._rows(game_id)
                self.assertGreaterEqual(len(rows), 7)
                for row in rows:
                    assert_valid_result_link(self, row)

    def test_regulation_groups_link_to_the_pages_that_list_them(self):
        for game_id in ("elden_ring", "err"):
            with self.subTest(game=game_id):
                wiki_search.clear_search_caches()
                found = {}
                for row in self._rows(game_id):
                    category = parse_qs(urlsplit(row["url"]).query).get("category")
                    if row["label"] in self.EXPECTED_CATEGORY:
                        found[row["label"]] = category[0]
                self.assertEqual(found, self.EXPECTED_CATEGORY)

    def test_catalogue_rows_without_a_route_key_are_not_searchable(self):
        rows = self._rows("elden_ring")
        self.assertNotIn("Alpha Broken", [row["label"] for row in rows])

    def test_catalogue_entity_types_have_detail_routes(self):
        from app.questlog_web.views_er_err_catalog import _ENTITY_FILES

        for entity_type in wiki_search.ER_CATALOG_ENTITY_TYPES:
            self.assertIn(entity_type, _ENTITY_FILES)


class MortalShellLinkTests(SimpleTestCase):
    def setUp(self):
        wiki_search.clear_search_caches()
        self.addCleanup(wiki_search.clear_search_caches)

    def test_every_link_resolves_and_items_use_their_own_page(self):
        rows = lambda name: Mock(return_value=[{"name": f"Alpha {name}"}])
        base = "app.mortal_shell_2.mortal_shell_2_reference"
        with (
            patch(f"{base}.weapon_reference_rows", rows("Weapon")),
            patch(f"{base}.shell_reference_rows", rows("Shell")),
            patch(f"{base}.tarstone_reference_rows", rows("Tarstone")),
            patch(f"{base}.item_reference_rows", rows("Item")),
            patch(
                "app.mortal_shell_2.mortal_shell_2_releases."
                "mortal_shell_2_boss_registry", rows("Boss"),
            ),
            patch.object(wiki_search, "_ms2_fingerprint", return_value=("t",)),
        ):
            result = _all_rows("mortal_shell_2")

        self.assertEqual(len(result), 5)
        for row in result:
            assert_valid_result_link(self, row)
        by_label = {row["label"]: row["url"] for row in result}
        self.assertEqual(
            by_label["Alpha Item"], reverse("questlog_web_ms2_items"),
        )
        self.assertTrue(
            by_label["Alpha Boss"].endswith("?category=bosses&q=Alpha+Boss"),
        )


class RemnantLinkTests(SimpleTestCase):
    def setUp(self):
        wiki_search.clear_search_caches()
        self.addCleanup(wiki_search.clear_search_caches)

    def test_every_catalog_category_links_to_a_live_page(self):
        from app.remnant_2.catalog import CATEGORIES

        catalog_map = {
            category: [{"id": number + 1, "name": f"Alpha {category}"}]
            for number, category in enumerate(CATEGORIES)
        }
        with patch("app.remnant_2.catalog.catalogs", return_value=catalog_map):
            rows = _all_rows("remnant_2")

        self.assertEqual(len(rows), len(CATEGORIES))
        for row in rows:
            assert_valid_result_link(self, row)


class EnshroudedLinkTests(SimpleTestCase):
    def setUp(self):
        wiki_search.clear_search_caches()
        self.addCleanup(wiki_search.clear_search_caches)

    def test_every_result_uses_a_known_category(self):
        from app.enshrouded import catalog as enshrouded_catalog

        data = {"by_category": {
            category: [{
                "kind": "item", "stable_id": category, "label": f"Alpha {category}",
                "route_key": f"alpha-{category}", "source_name": "x",
            }]
            for category in enshrouded_catalog.SEARCH_CATEGORY_ORDER
        }}
        enshrouded_catalog._SEARCH_HAYSTACKS = (None, {})
        with patch.object(enshrouded_catalog, "catalog", return_value=data):
            rows = wiki_search.search_wikis("alpha", game_id="enshrouded", limit=50)

        self.assertTrue(rows)
        for row in rows:
            assert_valid_result_link(self, row)
            category = urlsplit(row["url"]).path.strip("/").split("/")[-2]
            self.assertIn(category, enshrouded_catalog.CATEGORY_META)


class DragonsDogmaLinkTests(SimpleTestCase):
    def setUp(self):
        wiki_search.clear_search_caches()
        self.addCleanup(wiki_search.clear_search_caches)

    def test_entity_links_resolve(self):
        adapter = Mock(route_slug="dragons-dogma-2", entity_types=("npc", "item"))
        rows = [
            {"entity_type": entity_type, "route_key": f"k-{entity_type}",
             "label": f"Alpha {entity_type}", "icon_stable_id": None}
            for entity_type in adapter.entity_types
        ]
        with (
            patch(
                "app.dragons_dogma_2.game_wiki.search_entities",
                return_value=(None, rows),
            ),
            patch("app.dragons_dogma_2.game_wiki.wiki_adapter", return_value=adapter),
            patch("app.dragons_dogma_2.views._usable_icon_keys", return_value=set()),
        ):
            result = _all_rows("dragons_dogma_2")

        self.assertEqual(len(result), 2)
        for row in result:
            assert_valid_result_link(self, row)
