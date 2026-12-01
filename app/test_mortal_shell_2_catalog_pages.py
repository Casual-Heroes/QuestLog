import inspect
from contextlib import ExitStack
from unittest.mock import patch

from django.test import RequestFactory, SimpleTestCase
from django.urls import resolve

from app.mortal_shell_2.views import mortal_shell_2_catalog_detail
from app.mortal_shell_2.mortal_shell_2_reference import permanent_pickup_reference


class MortalShell2CatalogPageTests(SimpleTestCase):
    def setUp(self):
        self.request = RequestFactory().get("/")
        self.request.web_user = None
        self.integration = patch(
            "app.mortal_shell_2.mortal_shell_2_releases.integration_status",
            return_value={"release": {"release_id": "test"}},
        )
        self.integration.start()

    def tearDown(self):
        self.integration.stop()

    def _detail(self, category, source_id, patches):
        with ExitStack() as stack:
            render_view = stack.enter_context(
                patch("app.mortal_shell_2.views.render")
            )
            for patcher in patches:
                stack.enter_context(patcher)
            inspect.unwrap(mortal_shell_2_catalog_detail)(
                self.request, category, source_id,
            )
        context = render_view.call_args.args[2]
        self.assertEqual(
            render_view.call_args.args[1],
            "questlog_web/mortal_shell_2_catalog_detail.html",
        )
        return context

    def test_shell_tarstone_pickup_and_seal_have_detail_pages(self):
        cases = (
            ("shells", "Eredrim", [patch(
                "app.mortal_shell_2.mortal_shell_2_reference.shell_reference_rows",
                return_value=[{"source_id": "Eredrim", "name": "Eredrim"}],
            )]),
            ("tarstones", "Melee_Test", [
                patch(
                    "app.mortal_shell_2.mortal_shell_2_reference.tarstone_reference_rows",
                    return_value=[{"source_id": "Melee_Test", "name": "Test Stone"}],
                ),
                patch(
                    "app.mortal_shell_2.mortal_shell_2_reference.build_reference_data",
                    return_value={"weapons": []},
                ),
            ]),
            ("pickups", "bloodseed", [patch(
                "app.mortal_shell_2.mortal_shell_2_reference.permanent_pickup_reference",
                return_value={"items": [{"item_id": "bloodseed", "display_name": "Bloodseed"}]},
            )]),
            ("seals", "untarnished-seal", [patch(
                "app.mortal_shell_2.mortal_shell_2_reference.seal_reference",
                return_value={"seals": [{"seal_id": "untarnished-seal", "display_name": "Untarnished Seal"}]},
            )]),
        )
        for category, source_id, patches in cases:
            context = self._detail(category, source_id, patches)
            self.assertTrue(context["item"]["name"])
            self.assertEqual(context["category"], category)

    def test_catalog_lists_link_to_detail_pages(self):
        from pathlib import Path

        root = Path("app/mortal_shell_2/templates/questlog_web")
        self.assertIn(
            "/soulslike/mortal-shell-2/shells/",
            (root / "mortal_shell_2_shells.html").read_text(encoding="utf-8"),
        )
        self.assertIn(
            "/soulslike/mortal-shell-2/tarstones/",
            (root / "partials/ms2_tarstone_card.html").read_text(encoding="utf-8"),
        )
        self.assertIn(
            "/soulslike/mortal-shell-2/pickups/",
            (root / "mortal_shell_2_items.html").read_text(encoding="utf-8"),
        )

    def test_shared_database_shell_cards_link_to_detail_pages(self):
        from pathlib import Path

        source = Path(
            "app/questlog_web/templates/questlog_web/soulslike_database.html"
        ).read_text(encoding="utf-8")

        self.assertIn(
            "ms2CatalogDetailUrl('shells',item)",
            source,
        )
        self.assertIn("Open Shell details", source)

    def test_shared_database_shell_detail_route_opens_catalog_record(self):
        path = "/soulslike/database/mortal-shell-2/shells/Necrophage/"
        match = resolve(path)
        request = self.request

        with patch(
            "app.mortal_shell_2.mortal_shell_2_reference.shell_reference_rows",
            return_value=[{"source_id": "Necrophage", "name": "Lazlo"}],
        ), patch("app.mortal_shell_2.views.render") as render_view:
            inspect.unwrap(match.func)(request, **match.kwargs)

        context = render_view.call_args.args[2]
        self.assertEqual(context["category"], "shells")
        self.assertEqual(context["item"]["source_id"], "Necrophage")
        self.assertEqual(context["item"]["name"], "Lazlo")

    def test_familiarity_copy_resolves_stats_and_removes_game_markup(self):
        payload = permanent_pickup_reference()
        shard = next(
            item for item in payload["items"]
            if item["item_id"] == "strange-gear"
        )

        self.assertEqual(
            shard["stages"][0]["display_active_text"],
            "Cures Lightning and grants 50% Lightning mitigation for 30s",
        )
        self.assertEqual(
            shard["stages"][0]["display_passive_text"],
            "Grants 15% Lightning mitigation",
        )
        for item in payload["items"]:
            for stage in item.get("stages") or []:
                for field in ("display_active_text", "display_passive_text"):
                    self.assertNotIn("<", stage[field])
                    self.assertNotRegex(stage[field], r"\{[A-Z]\}")
