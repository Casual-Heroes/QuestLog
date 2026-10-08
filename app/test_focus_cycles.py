from datetime import date, datetime
from pathlib import Path

from django.template.loader import render_to_string
from django.test import RequestFactory, SimpleTestCase
from django.urls import reverse

from app.questlog_web.focus_cycles import (
    CREATOR_CYCLE_DDL,
    DOMAIN_CONFIG,
    LEARNING_CYCLE_DDL,
    _evidence_periods,
    _period_key,
    cycle_ddl,
)


class FocusCycleFoundationTests(SimpleTestCase):
    def test_creator_and_learning_records_are_physically_separate(self):
        creator_schema = "\n".join(CREATOR_CYCLE_DDL)
        learning_schema = "\n".join(LEARNING_CYCLE_DDL)
        for suffix in ("focus_cycles", "focus_checkins", "focus_reviews"):
            self.assertIn(f"creator_{suffix}", creator_schema)
            self.assertIn(f"learning_{suffix}", learning_schema)
            self.assertNotIn(f"learning_{suffix}", creator_schema)
            self.assertNotIn(f"creator_{suffix}", learning_schema)

    def test_cycle_lengths_are_product_choices_not_a_copied_ninety_day_tracker(self):
        source = Path(__file__).parent / "questlog_web/focus_cycles.py"
        text = source.read_text()
        self.assertIn("{4, 8, 12}", text)
        self.assertNotIn("90-Day Streamer", text)
        self.assertNotIn("Big E", text)

    def test_creator_and_learning_practices_have_distinct_jobs(self):
        creator = DOMAIN_CONFIG["creator"]["defaults"]
        learning = DOMAIN_CONFIG["learning"]["defaults"]
        self.assertEqual(len(creator["daily"]), 3)
        self.assertEqual(len(learning["daily"]), 3)
        self.assertNotEqual(
            {item[0] for item in creator["weekly"]},
            {item[0] for item in learning["weekly"]},
        )
        self.assertIn("retrieve", {item[0] for item in learning["daily"]})
        self.assertIn("harvest", {item[0] for item in creator["daily"]})

    def test_only_allowlisted_domains_can_generate_table_names(self):
        with self.assertRaisesRegex(ValueError, "valid QuestLog operating system"):
            cycle_ddl("creator; DROP TABLE web_users")

    def test_cycle_routes_are_owner_gated_os_endpoints(self):
        self.assertEqual(
            reverse("questlog_web_api_creator_os_cycle_checkin", args=[12]),
            "/api/creatoros/cycles/12/check-in/",
        )

    def test_weekly_periods_are_relative_to_the_cycle_not_the_calendar(self):
        start = date(2026, 12, 30)
        self.assertEqual(_period_key("weekly", start, start), "W01")
        self.assertEqual(_period_key("weekly", date(2027, 1, 5), start), "W01")
        self.assertEqual(_period_key("weekly", date(2027, 1, 6), start), "W02")
        self.assertEqual(
            reverse("questlog_web_api_learning_os_cycle_review", args=[9]),
            "/api/learningos/cycles/9/review/",
        )

    def test_shared_cycle_surface_uses_existing_csp_safe_form_handlers(self):
        template = (
            Path(__file__).parent
            / "questlog_web/templates/questlog_web/partials/focus_cycle.html"
        ).read_text()
        self.assertIn("data-creator-form", template)
        self.assertIn("data-learning-form", template)
        self.assertNotIn("onclick=", template)
        self.assertNotIn("style=", template)
        for phrase in (
            "Finite practice, visible evidence",
            "Start with an observable finish line",
            "Create evidence, not activity",
            "Let evidence change the next block",
        ):
            self.assertIn(phrase, template)
        summary = (
            Path(__file__).parent
            / "questlog_web/templates/questlog_web/partials/focus_cycle_summary.html"
        ).read_text()
        self.assertIn("Give the next chapter an outcome and finish line.", summary)
        self.assertIn("Open cycle", summary)
        self.assertNotIn("onclick=", summary)

    def test_active_cycle_surface_renders_for_both_operating_systems(self):
        practices = [
            {"key": "advance", "title": "Practice", "description": "Do the work",
             "completed": False, "manual_completed": False,
             "evidence_detected": False},
            {"key": "harvest", "title": "Capture", "description": "Keep a source",
             "completed": True, "manual_completed": False,
             "evidence_detected": True, "evidence_label": "Captured creator material"},
        ]
        active = {
            "id": 4, "title": "Build a useful body of work", "outcome": "Finish",
            "proof": "A working artifact", "boundary_text": "Eight hours weekly",
            "block_number": 1, "block_count": 3, "day_number": 2, "total_days": 84,
            "start_label": "Sep 24, 2026", "end_label": "Dec 16, 2026",
            "adherence_percent": 50, "completed_count": 3, "expected_count": 6,
            "progress_percent": 2, "has_started": True, "has_ended": False,
            "checkpoint_due": False, "daily": practices, "weekly": practices,
            "checkpoint": practices, "reviews": [],
        }
        request = RequestFactory().get("/")
        for domain in ("creator", "learning"):
            html = render_to_string(
                "questlog_web/partials/focus_cycle.html",
                {"focus_cycles": {
                    "available": True, "active": active, "history": [],
                    "name": "Focus Cycle", "purpose": "Build useful evidence.",
                }, "focus_domain": domain},
                request=request,
            )
            self.assertIn("Build a useful body of work", html)
            self.assertIn(f"/api/{domain}os/cycles/4/check-in/", html)
            self.assertIn("Counted from Captured creator material", html)

    def test_existing_creator_work_is_mapped_to_cycle_evidence(self):
        event_at = int(datetime(2026, 9, 25, 12, 0).timestamp())

        class Result:
            def __init__(self, rows):
                self.rows = rows

            def mappings(self):
                return self

            def all(self):
                return self.rows

        class DB:
            def execute(self, statement, values):
                if "FROM creator_project_tasks" in str(statement):
                    return Result([{"event_at": event_at}])
                return Result([])

        evidence = _evidence_periods(
            DB(), 7, "creator", date(2026, 9, 24), date(2026, 10, 21),
        )
        self.assertEqual(
            evidence[("advance", "2026-09-25")], "Completed project action",
        )
