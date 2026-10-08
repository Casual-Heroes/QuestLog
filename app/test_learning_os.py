from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace

from django.template.loader import render_to_string
from django.test import RequestFactory, SimpleTestCase, override_settings
from django.urls import reverse

from app.questlog_web.learning_os import (
    DDL, REVIEW_RATINGS, SCHEMA_VERSION, STARTER_SUBJECTS, _calendar_window,
    _learning_capacity_summary, _source_url,
    create_flashcard, create_starter_subjects, create_study_plan, repeat_study_plan,
    learning_os_environment_enabled,
    learning_os_user_allowed,
)


class LearningOSAccessTests(SimpleTestCase):
    def setUp(self):
        self.admin = SimpleNamespace(id=1, username="owner", is_admin=True, is_mod=False, is_vip=False)
        self.member = SimpleNamespace(id=7, username="learner", is_admin=False, is_mod=False, is_vip=False)

    @override_settings(IS_NON_PRODUCTION=False, LEARNING_OS_ENABLED=True, LEARNING_OS_ALLOWLIST=("learner",))
    def test_production_is_private_admin_incubation(self):
        self.assertTrue(learning_os_environment_enabled())
        self.assertTrue(learning_os_user_allowed(self.admin))
        self.assertFalse(learning_os_user_allowed(self.member))

    @override_settings(IS_NON_PRODUCTION=True, LEARNING_OS_ENABLED=True)
    def test_vip_tester_can_access_learning_os(self):
        self.member.is_vip = True
        self.assertTrue(learning_os_user_allowed(self.member))

    @override_settings(IS_NON_PRODUCTION=False, LEARNING_OS_ENABLED=False)
    def test_disabled_feature_denies_admin(self):
        self.assertFalse(learning_os_user_allowed(self.admin))


class LearningOSFoundationTests(SimpleTestCase):
    def test_schema_is_separate_and_covers_the_learning_loop(self):
        schema = "\n".join(DDL)
        self.assertEqual(SCHEMA_VERSION, "learning-os.focus-cycles.v3")
        for table in (
            "learning_workspaces", "learning_subjects", "learning_goals", "learning_notes",
            "learning_study_sessions", "learning_flashcards", "learning_flashcard_reviews",
            "learning_questions", "learning_test_attempts", "learning_reflections",
            "learning_study_plans", "learning_calendar_feeds",
            "learning_focus_cycles", "learning_focus_checkins", "learning_focus_reviews",
        ):
            self.assertIn(table, schema)
        self.assertNotIn("creator_publications", schema)
        self.assertNotIn("creator_media_assets", schema)

    def test_urls_use_a_canonical_unhyphenated_learningos_prefix(self):
        self.assertEqual(reverse("questlog_web_learning_os"), "/learningos/")
        self.assertEqual(reverse("questlog_web_api_learning_os_goal_create"), "/api/learningos/goals/")
        self.assertEqual(
            reverse("questlog_web_api_learning_os_flashcard_review", args=[12]),
            "/api/learningos/flashcards/12/review/",
        )
        self.assertEqual(
            reverse("questlog_web_api_learning_os_test_attempt", args=[9]),
            "/api/learningos/questions/9/attempt/",
        )
        self.assertEqual(reverse("questlog_web_api_learning_os_plan_create"), "/api/learningos/plans/")
        self.assertEqual(reverse("questlog_web_api_learning_os_cycle_create"), "/api/learningos/cycles/")
        self.assertEqual(
            reverse("questlog_web_api_learning_os_plan_repeat", args=[12]),
            "/api/learningos/plans/12/repeat/",
        )
        self.assertEqual(
            reverse("questlog_web_api_learning_os_starter_subjects"),
            "/api/learningos/subjects/starter-set/",
        )
        self.assertEqual(
            reverse("questlog_web_learning_os_calendar_feed", args=["private-token"]),
            "/learningos/calendar/private-token.ics",
        )

    def test_source_links_only_allow_http_and_https(self):
        self.assertEqual(_source_url("https://example.com/lesson"), "https://example.com/lesson")
        self.assertEqual(_source_url(""), "")
        with self.assertRaisesRegex(ValueError, "http or https"):
            _source_url("javascript:alert(1)")

    def test_flashcard_is_validated_before_database_write(self):
        class NoWriteDB:
            def execute(self, *args, **kwargs):
                raise AssertionError("invalid flashcard must not write")

        with self.assertRaisesRegex(ValueError, "Both sides"):
            create_flashcard(NoWriteDB(), 1, {"front": "", "back": "answer"})

    def test_review_scale_has_all_four_retrieval_choices(self):
        self.assertEqual(set(REVIEW_RATINGS), {"again", "hard", "good", "easy"})

    def test_template_is_csp_safe_and_has_no_creator_workflow(self):
        path = Path(__file__).parent / "questlog_web/templates/questlog_web/learning_os_app.html"
        template = path.read_text()
        self.assertNotIn("onclick=", template)
        self.assertNotIn('style=', template)
        self.assertIn('data-learning-goal-progress=', template)
        self.assertIn("cspSetStyle(bar, 'width', progress + '%')", template)
        for phrase in (
            "Turn curiosity into knowledge you can use.", "Subjects & goals", "Flashcards",
            "Practice tests", "Vision & reflection", "Save study session",
            "Manifestations here are intentional statements paired with evidence and a next step",
            "Actual time studied", "Study date", "60 minutes equals one hour.",
            "::-webkit-calendar-picker-indicator", "color-scheme: dark",
            "Goal progress", "This percentage is your estimate of progress toward completing this goal.",
        ):
            self.assertIn(phrase, template)
        self.assertNotIn("Publish", template)
        self.assertNotIn("Audience path", template)
        self.assertIn("Open CreatorOS calendar for", template)
        self.assertIn("target.searchParams.set('date', button.dataset.learningCalendarDate)", template)
        creator_template = (Path(__file__).parent / "questlog_web/templates/questlog_web/creator_os_app.html").read_text()
        self.assertIn("Open LearningOS calendar for", creator_template)
        self.assertIn("target.searchParams.set('date', day.dataset.calendarDateSelect)", creator_template)

    def test_all_multiline_fields_use_the_shared_markdown_editor(self):
        root = Path(__file__).parent / "questlog_web"
        template = (root / "templates/questlog_web/learning_os_app.html").read_text()
        script = (root / "static/questlog_web/os_markdown.js").read_text()
        self.assertIn("data-os-markdown-root", template)
        self.assertIn("questlog_web/os_markdown.js", template)
        self.assertIn("root.querySelectorAll('textarea').forEach(enhanceTextarea)", script)
        self.assertIn("root.querySelectorAll('[data-os-markdown], .whitespace-pre-line')", script)
        self.assertIn("escapeHtml(value)", script)
        self.assertNotIn("unsafe-inline", script)

    def test_learning_form_locks_before_showing_confirmation(self):
        root = Path(__file__).parent / "questlog_web"
        template = (root / "templates/questlog_web/learning_os_app.html").read_text()
        bindings = (root / "static/questlog_web/csp_event_bindings.js").read_text()
        busy = "form.dataset.learningBusy = 'true';"
        confirm = "form.dataset.confirm && !window.confirm(form.dataset.confirm)"
        self.assertLess(template.index(busy), template.index(confirm))
        self.assertIn("delete form.dataset.learningBusy;", template)
        self.assertIn(
            "event.target.matches('[data-learning-form], [data-creator-form]')",
            bindings,
        )
        self.assertIn("button[data-confirm], a[data-confirm], input[data-confirm]", bindings)

    def test_calendar_has_study_views_and_deterministic_month_window(self):
        window = _calendar_window("month", "2026-09-15")
        self.assertEqual(window["start"].isoformat(), "2026-08-31")
        self.assertEqual(window["end"].isoformat(), "2026-10-04")
        partial = (Path(__file__).parent / "questlog_web/templates/questlog_web/partials/learning_os_calendar.html").read_text()
        for phrase in ("Learning calendar", "Plan a study block", "Month", "Week", "Agenda",
                       "Complete &amp; log", "Private calendar subscription", "CreatorOS on",
                       "Planned duration", "Study date and start time",
                       "study hours planned", "hours remain"):
            self.assertIn(phrase, partial)
        self.assertNotIn("audience path", partial.lower())
        self.assertNotIn("publish content", partial.lower())
        self.assertIn("Day markers only · creator details stay in CreatorOS", partial)
        creator_partial = (Path(__file__).parent / "questlog_web/templates/questlog_web/partials/creator_os_calendar.html").read_text()
        self.assertIn("LearningOS on", creator_partial)
        self.assertIn("Day markers only · study details stay in LearningOS", creator_partial)

    def test_learning_capacity_reports_weekly_hours_remaining(self):
        class Result:
            def scalar(self):
                return 300

        class DB:
            sql = ""
            params = None

            def execute(self, statement, params):
                self.sql = str(statement)
                self.params = params
                return Result()

        db = DB()
        summary = _learning_capacity_summary(
            db,
            7,
            {"weekly_capacity_hours": 8},
            date(2026, 9, 16),
        )
        self.assertEqual(summary["allocated_hours"], 5)
        self.assertEqual(summary["capacity_hours"], 8)
        self.assertEqual(summary["remaining_hours"], 3)
        self.assertFalse(summary["is_over"])
        self.assertEqual(summary["period_label"], "Sep 14 to Sep 20")
        self.assertIn("status NOT IN ('skipped','cancelled')", db.sql)

    def test_recurring_study_plan_creates_expected_weekly_occurrences(self):
        class CaptureDB:
            def __init__(self):
                self.writes = []

            def execute(self, statement, values):
                self.writes.append(values)
                return SimpleNamespace()

        db = CaptureDB()
        create_study_plan(db, 3, {
            "title": "Practice Python", "method": "practice", "duration_minutes": "45",
            "scheduled_at": "2026-09-15T18:00", "recurrence_frequency": "weekly",
            "recurrence_interval": "1", "recurrence_total": "3",
        })
        self.assertEqual(len(db.writes), 3)
        self.assertEqual(
            [datetime.fromtimestamp(item["scheduled"]).date().isoformat() for item in db.writes],
            ["2026-09-15", "2026-09-22", "2026-09-29"],
        )

    def test_existing_plan_can_be_turned_into_recurring_dates(self):
        scheduled = int(datetime(2026, 9, 15, 18, 0).timestamp())

        class Result:
            def __init__(self, row=None):
                self.row = row

            def mappings(self):
                return self

            def first(self):
                return self.row

        class CaptureDB:
            def __init__(self):
                self.calls = []

            def execute(self, statement, values):
                sql = str(statement)
                self.calls.append((sql, values))
                if sql.lstrip().startswith("SELECT *"):
                    return Result({
                        "id": 12, "user_id": 3, "subject_id": None,
                        "goal_id": None, "title": "Practice Python",
                        "method": "practice", "duration_minutes": 45,
                        "definition_of_done": "Finish the lab", "notes": "",
                        "scheduled_at": scheduled, "recurrence_group_id": None,
                    })
                return Result()

        db = CaptureDB()
        repeat_study_plan(db, 3, 12, {
            "recurrence_frequency": "weekly", "recurrence_interval": "1",
            "additional_occurrences": "3",
        })
        update_values = next(values for sql, values in db.calls if sql.lstrip().startswith("UPDATE"))
        inserted = [values for sql, values in db.calls if sql.lstrip().startswith("INSERT")]
        self.assertEqual(update_values["total"], 4)
        self.assertEqual(len(inserted), 3)
        self.assertEqual(
            [datetime.fromtimestamp(item["scheduled"]).date().isoformat() for item in inserted],
            ["2026-09-22", "2026-09-29", "2026-10-06"],
        )

    def test_starter_subject_setup_is_additive_and_skips_existing_titles(self):
        class Result:
            def __init__(self, values=None):
                self.values = values or []

            def scalars(self):
                return self

            def all(self):
                return self.values

        class CaptureDB:
            def __init__(self):
                self.writes = []

            def execute(self, statement, values):
                if str(statement).lstrip().startswith("SELECT"):
                    return Result(["Security"])
                self.writes.append(values)
                return Result()

        db = CaptureDB()
        result = create_starter_subjects(db, 3)
        self.assertEqual(result, f"starter-subjects:{len(STARTER_SUBJECTS) - 1}")
        self.assertNotIn("Security", [item["title"] for item in db.writes])
        self.assertIn("Identity & Access Management (IAM)", [item["title"] for item in db.writes])

    def test_dashboard_automatically_ensures_starter_subjects(self):
        source = (Path(__file__).parent / "questlog_web/learning_os.py").read_text()
        dashboard_start = source.index("def load_dashboard")
        workspace_query = source.index('"SELECT * FROM learning_workspaces', dashboard_start)
        ensure_call = source.index("create_starter_subjects(db, user_id)", dashboard_start)
        self.assertLess(ensure_call, workspace_query)

    def test_navigation_places_learningos_inside_one_labs_destination(self):
        request = RequestFactory().get("/")
        request.session = {}
        admin_html = render_to_string(
            "questlog_web/partials/web_primary_navigation.html",
            {"web_user": SimpleNamespace(id=1, username="owner", is_admin=True, is_mod=False, is_vip=False),
             "active_page": "", "request": request},
        )
        member_html = render_to_string(
            "questlog_web/partials/web_primary_navigation.html",
            {"web_user": SimpleNamespace(id=2, username="member", is_admin=False, is_mod=False, is_vip=False),
             "active_page": "", "request": request},
        )
        self.assertIn('href="/labs/"', admin_html)
        self.assertNotIn('href="/learningos/"', admin_html)
        self.assertNotIn('href="/labs/"', member_html)

    def test_every_learning_workspace_view_renders_with_an_empty_account(self):
        request = RequestFactory().get("/learningos/")
        request.session = {}
        request.csp_nonce = "test-nonce"
        empty_data = {
            "workspace": None,
            "subjects": [], "goals": [], "notes": [], "sessions": [],
            "flashcards": [], "due_flashcards": [], "questions": [], "reflections": [],
            "stats": {"active_subjects": 0, "active_goals": 0,
                      "study_minutes_week": 0, "due_flashcards": 0,
                      "test_accuracy": None, "test_attempts": 0},
        }
        empty_data.update({
            "study_plans": [], "upcoming_plans": [], "calendar_feed": None,
            "creator_day_keys": [], "creator_days_count": 0,
            "calendar_mode": "month", "calendar_date": "2026-09-15",
            "calendar_previous_date": "2026-08-01", "calendar_next_date": "2026-10-01",
            "calendar_label": "September 2026", "calendar_days": [],
            "focus_cycles": {"available": False, "active": None, "history": [],
                             "name": "Learning Focus Cycle", "purpose": "Learn deliberately."},
        })
        for active_view in ("today", "cycle", "calendar", "subjects", "notes", "flashcards", "tests", "reflections"):
            html = render_to_string(
                "questlog_web/learning_os_app.html",
                {"learning_os": empty_data, "learning_os_view": active_view,
                 "web_user": SimpleNamespace(id=1, username="owner", is_admin=True),
                 "active_page": "learning_os", "request": request},
            )
            self.assertIn("LearningOS", html)
