from types import SimpleNamespace

from bs4 import BeautifulSoup
from django.template import Context, Template
from django.template.loader import render_to_string
from django.test import RequestFactory, SimpleTestCase
from django.urls import resolve

from app.templatetags.page_previews import ORIGIN


class PagePreviewTests(SimpleTestCase):
    def head(self, path, name=None, **extra):
        request = RequestFactory().get(path, HTTP_HOST="other.invalid")
        request.resolver_match = resolve(request.path_info)
        ctx = dict(request=request, **extra)
        if name:
            html = render_to_string("questlog_web/" + name + ".html", ctx)
        else:
            html = Template('{% extends "questlog_web/base_web.html" %}'
                            '{% block title %}{{ name_for_page }}{% endblock %}').render(Context(ctx))
        doc = BeautifulSoup(html.partition("</head>")[0], "html.parser")
        data = {}
        for key in ("og:title", "og:description", "og:url", "og:image",
                    "twitter:title", "twitter:description"):
            tags = doc.find_all("meta", attrs={"property" if key.startswith("og:") else "name": key})
            self.assertEqual(len(tags), 1, key)
            data[key] = tags[0]["content"]
        self.assertNotIn("other.invalid", str(data))
        self.assertNotIn("PRIVATE_SENTINEL", str(data))
        return data

    def test_guest_and_owner_feature_cards(self):
        for section, label in (("runs", "Start a Journey"), ("my_builds", "My Builds")):
            path = "/soulslike/" + section.replace("_", "-") + "/"
            for guest in (True, False):
                with self.subTest(section=section, guest=guest):
                    result = self.head(path + "?next=PRIVATE_SENTINEL", "sl_" + section + ("_guest" if guest else ""),
                                       web_user=None if guest else SimpleNamespace(id=10, username="PRIVATE_SENTINEL"))
                    self.assertEqual(result["og:url"], ORIGIN + path)
                    self.assertEqual(result["og:title"], label + " | QuestLog")
                    self.assertEqual(result["twitter:title"], result["og:title"])
                    self.assertEqual(result["twitter:description"], result["og:description"])

    def test_catalog_markup_and_distinct_urls(self):
        for number in (1, 2):
            path = f"/soulslike/database/elden-ring/weapons/{number}/"
            title = f'Blade "{number}" & Shield'
            card = self.head(path, name_for_page=title)
            self.assertIn(title, card["og:title"])
            self.assertEqual(card["og:url"], ORIGIN + path)
            self.assertIn("/hub-covers/elden-ring.", card["og:image"])

    def test_private_parameters_never_become_a_card(self):
        for path in ("/messages/22/", "/soulslike/runs/PRIVATE_SENTINEL/",
                     "/soulslike/database/elden-ring-convergence/builds/PRIVATE_SENTINEL/"):
            card = self.head(path, name_for_page="PRIVATE_SENTINEL")
            self.assertEqual(card["og:url"], ORIGIN + ("/soulslike/runs/" if "/runs/" in path else ""))

    def test_home_and_existing_special_cards(self):
        self.assertEqual(self.head("/")["og:title"], "QuestLog - Keep What You Play")
        self.assertEqual(self.head("/ffxiv/tools/gathering/")["og:url"], ORIGIN + "/ffxiv/tools/gathering/")

    def test_published_and_private_records(self):
        for path in ("/soulslike/mortal-shell-2/builds/example/",
                     "/soulslike/crimson-desert/builds/example/"):
            public = self.head(path, build={"is_public": 1}, name_for_page="Fixture")
            self.assertEqual(public["og:url"], ORIGIN + path)
            self.assertIn("Fixture", public["og:title"])
            private = self.head(path, build={"is_public": 0}, name_for_page="PRIVATE_SENTINEL")
            self.assertEqual(private["og:url"], ORIGIN + "/soulslike/my-builds/")
        path = "/soulslike/runs/public-123/"
        self.assertEqual(self.head(path, is_public=True, name_for_page="Published")["og:url"], ORIGIN + path)
        self.assertEqual(self.head(path, is_public=False, name_for_page="PRIVATE_SENTINEL")["og:url"],
                         ORIGIN + "/soulslike/runs/")

    def test_other_sections_and_search(self):
        for path in ("/communities/example/", "/gamer-hubs/example/", "/creators/fixture/",
                     "/u/fixture/", "/blog/example/", "/survival/enshrouded/wiki/search/",
                     "/discover/", "/lfg/", "/lfg/calendar/", "/soulslike/database/elden-ring/map/"):
            with self.subTest(path=path):
                card = self.head(path + "?q=PRIVATE_SENTINEL", name_for_page="Example")
                self.assertEqual(card["og:url"], ORIGIN + path)
                self.assertNotEqual(card["og:title"], "QuestLog - Keep What You Play")

    def test_only_one_supported_journey_game_survives(self):
        path = "/soulslike/runs/"
        card = self.head(path + "?game=err&key=PRIVATE_SENTINEL")
        self.assertEqual(card["og:url"], ORIGIN + path + "?game=err")
        self.assertIn("Elden Ring Reforged", card["og:title"])
        self.assertIn("elden-ring-reforged.", card["og:image"])
        for query in ("?game=PRIVATE_SENTINEL", "?game=err&game=nrftw"):
            self.assertEqual(self.head(path + query)["og:url"], ORIGIN + path)

    def test_fixed_questlog_paths_have_their_own_default_url(self):
        from app.questlog_web.urls import urlpatterns
        from app.templatetags.page_previews import page_preview

        from django.urls import URLResolver

        def pages(patterns, prefix=""):
            for entry in patterns:
                route = prefix + str(entry.pattern)
                if isinstance(entry, URLResolver):
                    yield from pages(entry.url_patterns, route)
                else:
                    yield route, entry

        checked = set()
        for route, pattern in pages(urlpatterns):
            if not route.endswith("/") or "<" in route or "api/" in route or not pattern.name:
                continue
            request = RequestFactory().get("/" + route + "?secret=PRIVATE_SENTINEL")
            request.resolver_match = resolve(request.path_info)
            with self.subTest(route=route):
                data = page_preview(Context({"request": request}))
                self.assertEqual(data.get("url"), ORIGIN + request.path_info)
                self.assertNotIn("PRIVATE_SENTINEL", str(data))
                checked.add(route)
        self.assertGreater(len(checked), 100)

    def test_public_group_and_arena_paths(self):
        card = self.head("/lfg/PRIVATE_SENTINEL/", group_id=42)
        self.assertEqual(card["og:url"], ORIGIN + "/lfg/42/")
        self.assertEqual(self.head("/lfg/42/", group_id=42)["og:url"], card["og:url"])
        arena = "/stream-arena/example/"
        self.assertEqual(self.head(arena, arena_session={"id": 1})["og:url"], ORIGIN + arena)
        self.assertEqual(self.head(arena, arena_session=None)["og:url"], ORIGIN)
