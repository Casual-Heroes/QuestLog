import inspect
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import RequestFactory, SimpleTestCase

from app.ffxiv.views_ffxiv_housing import (
    _housing_character_default,
    ffxiv_housing,
)


class FfxivHousingDefaultTests(SimpleTestCase):
    def test_main_character_supplies_datacenter_and_world(self):
        character = SimpleNamespace(datacenter="Crystal", world="Goblin")
        db = MagicMock()
        db.query.return_value.filter_by.return_value.first.return_value = character
        session = MagicMock()
        session.__enter__.return_value = db
        session.__exit__.return_value = False

        with patch(
            "app.ffxiv.views_ffxiv_housing.get_db_session",
            return_value=session,
        ):
            result = _housing_character_default(SimpleNamespace(id=42))

        self.assertEqual(result, {"datacenter": "Crystal", "world": "Goblin"})
        db.query.return_value.filter_by.assert_called_once_with(
            user_id=42, is_primary=True,
        )

    def test_anonymous_user_has_no_character_default(self):
        self.assertEqual(_housing_character_default(None), {})

    def test_housing_view_passes_character_default_to_template(self):
        user = SimpleNamespace(id=42, is_admin=False)
        request = RequestFactory().get("/ffxiv/tools/housing/")
        with (
            patch(
                "app.ffxiv.views_ffxiv_housing.get_web_user",
                return_value=user,
            ),
            patch(
                "app.ffxiv.views_ffxiv_housing._housing_character_default",
                return_value={"datacenter": "Crystal", "world": "Goblin"},
            ),
            patch("django.shortcuts.render") as render_view,
        ):
            inspect.unwrap(ffxiv_housing)(request)

        context = render_view.call_args.args[2]
        self.assertEqual(
            context["housing_character_default"],
            {"datacenter": "Crystal", "world": "Goblin"},
        )

    def test_template_autoselects_and_loads_main_character_world(self):
        template = Path(
            "app/ffxiv/templates/questlog_web/ffxiv_housing.html"
        ).read_text(encoding="utf-8")

        self.assertIn('json_script:"housing-character-default"', template)
        self.assertIn("characterDefault.datacenter", template)
        self.assertIn("characterDefault.world", template)
        self.assertIn("populateWorlds(dcSelect.value, characterDefault.world)", template)
        self.assertIn("loadPlots(currentWid)", template)


class FfxivHousingEligibilityTests(SimpleTestCase):
    def test_paissadb_purchase_system_flags_and_missing_eligibility(self):
        from app.ffxiv.views_ffxiv_housing import _shape_world_data

        raw = {
            "name": "Halicarnassus",
            "districts": [{
                "id": 339,
                "name": "Mist",
                "open_plots": [
                    {"ward_number": 0, "plot_number": i, "purchase_system": flags}
                    for i, flags in enumerate([0, 1, 2, 3, 4, 5, 7, None])
                ],
            }],
        }
        results = _shape_world_data(raw)["districts"][0]["plots"]
        self.assertEqual(
            [(plot["purchase_system"], plot["free_company_eligible"], plot["personal_eligible"]) for plot in results],
            [
                ("FCFS", False, False), ("Lottery", False, False),
                ("FCFS", True, False), ("Lottery", True, False),
                ("FCFS", False, True), ("Lottery", False, True),
                ("Lottery", True, True), ("Unknown", None, None),
            ],
        )
