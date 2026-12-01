import inspect
from unittest.mock import patch

from django.test import RequestFactory, SimpleTestCase

from app.questlog_web.views_er_err_catalog import (
    _system_catalog_rows,
    er_err_catalog_detail,
)


class ErrSystemDetailPageTests(SimpleTestCase):
    PAYLOADS = {
        "affinities": {"affinities": [{
            "name": "Astral", "effect": "Magic affinity effect.",
            "weapon_count": 12, "damage_types": ["Magic"],
            "scaling_stats": ["INT"],
        }]},
        "enkindling": {"affixes": [{
            "name": "Sanguine", "affinity": "Blood",
            "tiers": [{"star": 3, "text": "+18 Fire on weapon hit."}],
        }]},
        "fortunes": {"fortunes": [{
            "name": "Spellsword", "description": "Alternating attacks empower each other.",
            "buffs": ["Spell to melee"], "drawbacks": [],
        }]},
        "curios": {"curios": [{
            "name": "Black Knife Curio", "trigger": "On stance break",
            "choices": [{"name": "Power", "description": "Gain power."}],
        }]},
        "runeforging": {"categories": [{
            "great_rune": "Godrick's Great Rune", "category": "Grafted",
            "cost_pieces": 3, "max_forges": 4,
            "binding_runes": [{"name": "Grafted Arcane", "effect": "+4 Arcane"}],
        }]},
        "ashes": {"aow": [{
            "name": "Lion's Claw", "description": "Somersault into a heavy attack.",
            "affinity": "Heavy", "regulation_verified": True,
        }]},
        "classes": {"classes": [{
            "name": "Prisoner", "level": 9, "vigor": 11, "mind": 12,
        }]},
        "spirits": {"ashes": [{
            "name": "Lone Wolf Ashes", "passive_behavior": "Summons three wolves.",
        }]},
        "tears": {"tears": [{
            "name": "Stonebarb Cracked Tear", "effect": "Boosts stance damage.",
        }]},
    }

    def tearDown(self):
        _system_catalog_rows.cache_clear()

    def test_every_err_system_row_gets_a_stable_detail_route(self):
        for category, payload in self.PAYLOADS.items():
            _system_catalog_rows.cache_clear()
            with patch(
                "app.questlog_web.views_er_err_catalog._view_json_payload",
                return_value=payload,
            ):
                rows = _system_catalog_rows("err", category)
            self.assertEqual(len(rows), 1)
            self.assertTrue(rows[0]["route_key"])
            self.assertTrue(rows[0]["regulation_verified"])

    def test_shared_system_pages_are_available_to_vanilla_er(self):
        for category in ("affinities", "ashes", "classes", "spirits", "tears"):
            _system_catalog_rows.cache_clear()
            with patch(
                "app.questlog_web.views_er_err_catalog._view_json_payload",
                return_value=self.PAYLOADS[category],
            ):
                rows = _system_catalog_rows("elden_ring", category)
            self.assertEqual(len(rows), 1)

        for category in ("enkindling", "fortunes", "curios", "runeforging"):
            self.assertEqual(_system_catalog_rows("elden_ring", category), ())

    def test_system_detail_uses_dedicated_player_facing_template(self):
        request = RequestFactory().get("/")
        request.web_user = None
        source = {
            "route_key": "sanguine", "name": "Sanguine",
            "description": "+18 Fire on weapon hit.", "kind": "Enkindling",
            "tiers": [{"star": 3, "text": "+18 Fire on weapon hit."}],
        }
        with (
            patch(
                "app.questlog_web.views_er_err_catalog._route_index",
                return_value={"sanguine": source},
            ),
            patch("app.questlog_web.views_er_err_catalog.render") as render_view,
        ):
            inspect.unwrap(er_err_catalog_detail)(
                request, "elden-ring-reforged", "enkindling", "sanguine",
            )
        self.assertEqual(
            render_view.call_args.args[1],
            "questlog_web/er_err_system_detail.html",
        )
        self.assertEqual(render_view.call_args.args[2]["item"]["name"], "Sanguine")

    def test_database_lists_link_all_new_detail_families(self):
        template = (
            __import__("pathlib").Path(
                "app/questlog_web/templates/questlog_web/soulslike_database.html"
            ).read_text(encoding="utf-8")
        )
        self.assertIn("const erSystemDetailUrl", template)
        for category in ("enkindling", "fortunes", "curios", "runeforging"):
            self.assertIn(
                f"/soulslike/database/elden-ring-reforged/{category}/",
                template,
            )
        for category in ("affinities", "ashes", "classes", "spirits", "tears"):
            self.assertIn(f"erSystemDetailUrl('{category}'", template)
