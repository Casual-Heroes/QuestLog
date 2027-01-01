from contextlib import nullcontext
from inspect import unwrap
from types import SimpleNamespace
from unittest.mock import patch

from bs4 import BeautifulSoup
from django.http import Http404
from django.template.loader import render_to_string
from django.test import RequestFactory, SimpleTestCase
from django.urls import resolve
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.communities_social.tests.test_event_series import CommunityReplayMixin
from app.communities_social.share_paths import ORIGIN, include_focus, preview
from app.questlog_web.models import (
    PlatformType, WebCommunity, WebCommunityEvent, WebCommunityPost,
    WebLFGGroup, WebUser, WebUserBlock,
)


def community_scripts(html: str) -> list[str]:
    document = BeautifulSoup(html, "html.parser")
    scripts = (tag.get_text() for tag in document.find_all("script"))
    return [
        script for script in scripts
        if "function communityBase()" in script or "function shareQuestLogLink(" in script
    ]


class SharePathTests(CommunityReplayMixin, SimpleTestCase):
    base = "/communities/example/"

    def setUp(self):
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        WebCommunity.metadata.create_all(engine, tables=[model.__table__ for model in (
            WebCommunity, WebCommunityEvent, WebCommunityPost, WebUser, WebUserBlock, WebLFGGroup,
        )])
        self.db = Session(engine)
        self.addCleanup(self.db.close)
        self.community = WebCommunity(id=1, owner_id=7, name="Example", platform=PlatformType.DISCORD,
                                      created_at=1, updated_at=1, allow_discovery=True)
        self.author = WebUser(id=7, username="fixture", created_at=1, updated_at=1)
        self.post = WebCommunityPost(id=393, community_id=1, author_id=7, created_at=1, updated_at=1,
                                     content='Test "><script>alert(1)</script>', media_type="image",
                                     media_url="/media/uploads/test.webp")
        self.event = WebCommunityEvent(id=393, community_id=1, created_by=7, title="Fixture event",
                                       starts_at=2000000000, created_at=1, updated_at=1)
        self.db.add_all([self.author, self.community, self.post, self.event])
        self.db.flush()

    def card(self, kind="posts", viewer=None):
        return preview(self.db, self.community, viewer, self.base, kind, 393)

    def test_mixed_case_script_elements(self):
        script = "function communityBase() {}"
        html = f'<!-- <script>{script}</script> --><SCRIPT data-note=">">{script}</ScRiPt>'
        self.assertEqual(community_scripts(html), [script])

    def test_real_routes_and_server_rendered_cards(self):
        for kind in ("posts", "events"):
            path = f"{self.base}{kind}/393/"
            match = resolve(path)
            request = RequestFactory().get(path + "?token=omit")
            request.web_user = None
            with patch("app.questlog_web.views_pages.get_db_session", return_value=nullcontext(self.db)), \
                 patch("app.communities_social.gamer_hubs.hub_table_available", return_value=False), \
                 patch("app.communities_social.views_gamer_hubs.parent_hub_context", return_value={}), \
                 patch("app.questlog_web.views_pages.render",
                       side_effect=lambda req, template, context: render_to_string(template, context)):
                html = unwrap(match.func)(request, **match.kwargs)
            scripts = community_scripts(html)
            self.assertEqual(len(scripts), 2)
            self.assertCommunityScripts(scripts)
            head = html.split("</head>")[0]
            self.assertEqual(head.count('property="og:url"'), 1)
            self.assertIn(f'property="og:url" content="{ORIGIN}{path}"', head)
            self.assertIn(f'rel="canonical" href="{ORIGIN}{path}"', head)
            self.assertNotIn("token=omit", head)
            self.assertNotIn("<script>alert(1)", head)
            self.assertIn("Test &quot;&gt;" if kind == "posts" else "Fixture event", head)
            for parent in ("gamer-hubs/12", "gamer-hubs/example"):
                self.assertEqual(resolve(f"/{parent}/{kind}/393/").kwargs["kind"], kind)

    def test_signed_in_viewer_cannot_publish_private_previews(self):
        for kind in ("posts", "events"):
            self.assertEqual(self.card(kind, self.author), self.card(kind))
        self.community.allow_discovery = False
        for kind in ("posts", "events"):
            with self.assertRaises(Http404):
                self.card(kind, self.author)

    def test_linked_event_uses_source_for_preview_and_rsvp(self):
        self.community.community_group_id = 1
        self.community.is_primary = True
        secondary = WebCommunity(id=2, owner_id=7, name="Example", platform=PlatformType.FLUXER,
                                 community_group_id=1, created_at=1, updated_at=1, allow_discovery=True)
        self.db.add(secondary)
        self.event.community_id = 2
        path = self.base + "events/393/"
        request = RequestFactory().get(path)
        request.web_user = None
        match = resolve(path)
        with patch("app.questlog_web.views_pages.get_db_session", side_effect=lambda: nullcontext(self.db)), \
             patch("app.communities_social.gamer_hubs.hub_table_available", return_value=False), \
             patch("app.communities_social.views_gamer_hubs.parent_hub_context", return_value={}), \
             patch("app.questlog_web.views_pages.render", side_effect=lambda req, template, ctx: ctx):
            view = unwrap(match.func)
            ctx = view(request, **match.kwargs)
            self.assertEqual(ctx["community_id"], 2)
            self.assertEqual(ctx["share_card"]["url"], ORIGIN + path)
            for field, bad in (("allow_discovery", False), ("is_active", False),
                               ("is_banned", True), ("community_group_id", 3)):
                old = getattr(secondary, field)
                setattr(secondary, field, bad)
                with self.assertRaises(Http404):
                    view(request, **match.kwargs)
                setattr(secondary, field, old)

    def test_discussion_outlives_event_but_respects_cancellation(self):
        self.event.starts_at = 1
        self.post.event_id = self.event.id
        with self.assertRaises(Http404):
            self.card("events")
        self.assertEqual(self.card()["url"], ORIGIN + self.base + "posts/393/")
        self.event.is_cancelled = True
        with self.assertRaises(Http404):
            self.card()

    def test_excluded_content(self):
        for obj, field, value in (
            (self.community, "allow_discovery", False), (self.community, "is_banned", True),
            (self.post, "is_deleted", True), (self.post, "parent_id", 1),
            (self.post, "community_id", 2), (self.author, "is_hidden", True),
            (self.author, "is_banned", True), (self.author, "allow_discovery", False),
            (self.post, "lfg_group_id", 777),
        ):
            original = getattr(obj, field)
            setattr(obj, field, value)
            with self.assertRaises(Http404):
                self.card()
            setattr(obj, field, original)
        self.db.add(WebUserBlock(blocker_id=7, blocked_id=8, created_at=1))
        with self.assertRaises(Http404):
            self.card(viewer=SimpleNamespace(id=8))
        self.post.event_id = 393
        self.event.is_cancelled = True
        for kind in ("events", "posts"):
            with self.assertRaises(Http404):
                self.card(kind)

    def test_images_and_focus_outside_page(self):
        self.assertEqual(self.card()["image"], ORIGIN + "/media/uploads/test.webp")
        for url in ("https://invalid.example/test.png", "/media/uploads/../private.png", "/media/uploads/x.svg"):
            self.post.media_url = url
            self.assertTrue(self.card()["image"].endswith("/ql-logo.png"))
        for kind, count in (("posts", 20), ("events", 10)):
            page = [SimpleNamespace(id=i) for i in range(count)]
            request = SimpleNamespace(GET={"focus": "393"}, web_user=None)
            for _ in range(2):
                include_focus(self.db, self.community, kind, request, page)
            self.assertEqual([row.id for row in page], [393, *range(count)])
