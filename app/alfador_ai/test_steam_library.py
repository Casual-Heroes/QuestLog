"""Synthetic-only contract replay with an isolated permission table."""
import json
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from django.conf import settings
from django.http import Http404
from django.test import RequestFactory, SimpleTestCase
from django.template import Context, Engine
from . import personal_read as api, steam_library as lib, test_personal_read as legacy

CASES = []


def game(app, title, minutes=0, recent=0, last=None):
    return dict(appid=app, name=title, playtime_forever=minutes,
                playtime_2weeks=recent, rtime_last_played=last)


def visible(rows):
    return dict(visibility="verified", public_apps={g["appid"]: True for g in rows},
                owned={"response": dict(game_count=len(rows), games=rows)})


class Library(SimpleTestCase):
    db = legacy.PersonalReadsTests.db
    pending = legacy.PersonalReadsTests.pending
    approved = legacy.PersonalReadsTests.approved
    issued = legacy.PersonalReadsTests.issued
    post = legacy.PersonalReadsTests.post
    request_data = legacy.PersonalReadsTests.request_data

    def setUp(self):
        self.enterContext(patch("time.time", return_value=1798387200))
        legacy.PersonalReadsTests.setUp(self)
        lib.CONSENT.create(self.engine)
        self.enterContext(patch.dict(os.environ, ALFADOR_STEAM_LIBRARY_ENABLED="true"))
        self.link = self.enterContext(patch.object(lib, "link", return_value=("fixture-link", "first")))
        self.save(True)
        self.rows = [game(1, "Baldur’s Gate™ 3", 5000, 8, self.now-86400),
                     game(2, "Grand Theft Auto V", 800, 200, self.now-120),
                     game(3, "Caf\u200bé\x00\u202e Gate®"), game(4, "Hidden")]
        self.library = visible(self.rows)
        self.library["public_apps"][4] = False
        self.fetch = self.enterContext(patch.object(lib, "fetch", return_value=self.library))

    def save(self, value):
        with self.db() as db:
            lib.save(db, 1, value)

    def check(self, case, args=None, status="ready", http=200, **kw):
        code, body = self.post(lib.OP, args, **kw)
        self.assertEqual((code, body.get("status", body.get("error"))), (http, status))
        text = json.dumps(body)
        self.assertLess(len(text), 64000)
        for bad in ("Hidden", "fixture-link", "device_id", "steam_id", "token", "public_apps"):
            self.assertNotIn(bad, text)
        if status == "ready":
            self.assertEqual(set(body), set("schema operation status fetched_at total_games unplayed_games matched games".split()))
            for row in body["games"]:
                self.assertTrue(row["name"].isprintable())
                self.assertEqual(set(row), set("app_id name minutes_total minutes_two_weeks last_played".split()))
        else:
            self.assertEqual(set(body), {"schema","operation","status"} if http==200 else {"schema","error"})
        CASES.append(dict(case=case, operation=lib.OP, args=args or {}, http=http, body=body))
        return body

    def test_ranking(self):
        self.assertEqual(self.check("lifetime")["games"][0]["app_id"], 1)
        result = self.check("fortnight", dict(show="recent", order="most_played", limit=1))
        self.assertEqual((result["matched"], result["games"][0]["app_id"]), (2,2))
        self.assertEqual(self.check("played",dict(show="played"))["matched"],2)
        r = self.check("unplayed_random",dict(show="unplayed",order="random"))
        self.assertEqual(r["games"][0]["name"],"Café Gate®")
        self.assertEqual((r["total_games"],r["unplayed_games"]),(3,1))
        for order,ids in [("least_recent",[1,2,3]),("most_recent",[2,1,3]),("name",[1,3,2])]:
            self.assertEqual([g["app_id"] for g in self.check(order,dict(order=order))["games"]],ids)

    def test_search(self):
        for i,(term,ids) in enumerate([("Baldurs Gate 3",[1]),("bALDur's-GATE 3",[1]),
                ("GTA 5",[2]),("C a F E",[3]),("gate",[1,3]),("unlisted",[]),
                ("grand theft auto 5",[2]),("GTA V",[2]),("BG3",[1]),("Hidden",[])]):
            r=self.check("search_"+str(i),dict(search=term))
            self.assertEqual([g["app_id"] for g in r["games"]],ids)

    def test_large(self):
        self.fetch.return_value=visible([game(i, f"Example {i:04}", i, i%200) for i in range(1,5001)])
        r=self.check("large",dict(limit=2))
        self.assertEqual((r["matched"], r["games"][0]["app_id"]),(5000,5000))
        self.assertEqual(self.check("large_search",dict(search="5000"))["matched"],1)

    def test_unavailable(self):
        self.rows[0].pop("playtime_2weeks")
        self.assertIsNone(self.check("unknown_time")["games"][0]["minutes_two_weeks"])
        self.check("incomplete_recent",dict(show="recent"),"unavailable")
        self.fetch.return_value={"visibility":"private"}
        self.check("private",status="private")
        self.fetch.return_value={"visibility":"verified","owned":{"response":{}}}
        self.check("ambiguous",status="unavailable")
        self.fetch.return_value=visible([])
        self.assertEqual(self.check("verified_empty")["total_games"],0)
        self.fetch.return_value=visible(self.rows)
        self.fetch.return_value["public_apps"]={}
        self.check("unknown_privacy",status="unavailable")
        self.fetch.side_effect=TimeoutError
        self.check("outage",status="unavailable")

    def test_limits(self):
        for _ in range(12):
            self.assertEqual(self.post(lib.OP)[0],200)
        self.check("limited",status="rate_limited",http=429)
        self.assertEqual(self.fetch.await_count,12)

    def test_authority(self):
        self.check("wrong_owner",grant=self.other,status="not_authorized",http=403)
        self.check("wrong_device",device="another-device",status="invalid_grant",http=401)
        self.link.return_value=(None,None)
        self.check("not_linked",status="not_linked")
        self.save(False)
        self.check("off",status="permission_denied",http=403)
        self.fetch.assert_not_called()

    def test_changed(self):
        def revoke(_):
            self.save(False)
            return self.library
        self.fetch.side_effect=revoke
        self.check("off_during_read",status="permission_denied",http=403)
        self.save(True)
        def relink(_):
            self.link.return_value=("replacement","second")
            return self.library
        self.fetch.side_effect=relink
        self.check("link_changed",status="permission_denied",http=403)

    def test_invalid(self):
        for args in [dict(limit=True),dict(limit=0),dict(limit=26),dict(search=""),dict(search="™?!"),
                     dict(show="hidden"),dict(search="a"*81),dict(order="bad"),dict(owner=1)]:
            self.assertEqual(self.post(lib.OP,args)[0],400)
        self.fetch.assert_not_called()

    def submit_library(self, owner=1, csrf=True, **data):
        req = RequestFactory(enforce_csrf_checks=True).post(
            "/alfador/settings/personal-access/", data=data, secure=True, HTTP_ORIGIN="https://testserver"
        )
        req.session = {"web_user_id": owner}
        if csrf:
            req.COOKIES[settings.CSRF_COOKIE_NAME] = "s"*32
            req.META["HTTP_X_CSRFTOKEN"] = "s"*32
        user = SimpleNamespace(id=owner, is_admin=True)
        with patch("app.alfador_ai.web_body.get_web_user", return_value=user):
            return api.manage(req).status_code

    def library_page(self):
        templates = Path(__file__).resolve().parents[1] / "questlog_web/templates"
        template = Engine(dirs=[templates]).get_template("alfador_ai/personal_access.html")
        return template.render(Context({"alfador_personal_access": api.panel(1)}))

    def test_inactive_link_withdrawal(self):
        for link in ((None, None), api.Denied("permission_denied", 403), ("replacement", "second")):
            with self.subTest(link=link):
                self.link.side_effect = None
                self.link.return_value = ("fixture-link", "first")
                self.save(True)
                self.link.side_effect = link if isinstance(link, api.Denied) else None
                self.link.return_value = link
                page = self.library_page()
                self.assertIn("Your saved permission is inactive", page)
                self.assertNotIn("Library reads are paused", page)
                self.assertEqual(page.count('name="steam_library"'), 1)
                self.assertIn('name="steam_library" value="no"', page)
                code, body = self.post(lib.OP)
                self.assertTrue(code == 403 or body.get("status") == "not_linked")
                self.assertEqual(self.submit_library(csrf=False, steam_library="no"), 403)
                with self.assertRaises(Http404):
                    self.submit_library(owner=2, steam_library="no")
                self.assertTrue(api.panel(1)["library_withdrawal"])
                self.assertEqual(self.submit_library(steam_library="no"), 302)
                self.link.side_effect = None
                self.link.return_value = ("fixture-link", "first")
                with self.db() as db:
                    self.assertFalse(lib.saved_opt_in(db, 1))
                self.assertEqual(self.post(lib.OP)[0], 403)
                self.assertFalse(api.panel(1)["library_on"])
                self.fetch.assert_not_called()

    def test_library_panel_states(self):
        self.assertIn('aria-checked="true" value="no">On', self.library_page())
        with patch.dict(os.environ, ALFADOR_STEAM_LIBRARY_ENABLED="false"):
            self.assertIn("Library reads are paused", self.library_page())
        self.save(False)
        self.assertIn('aria-checked="false" value="yes">Off', self.library_page())
        lib.CONSENT.drop(self.engine)
        self.assertNotIn('id="steam-library"', self.library_page())

    def test_form(self):
        form = self.submit_library
        self.assertEqual(form(csrf=False,steam_library="no"),403)
        with self.assertRaises(Http404):
            form(owner=2,steam_library="no")
        self.assertEqual(form(steam_library="yes",enabled="yes"),400)
        self.assertEqual(form(steam_library="no"),302)
        self.assertFalse(api.panel(1)["library_on"])
        self.assertEqual(form(steam_library="yes"),302)
        self.assertTrue(api.panel(1)["library_on"])
        self.assertFalse(api.panel(1).get("personal_enabled"))
        with patch.dict(os.environ, ALFADOR_STEAM_LIBRARY_ENABLED="false"):
            self.assertEqual(self.post(lib.OP)[0],403)

            self.assertTrue(api.panel(1)["library_withdrawal"])
            self.assertEqual(form(csrf=False, steam_library="no"), 403)
            with self.assertRaises(Http404):
                form(owner=2, steam_library="no")
            self.assertTrue(api.panel(1)["library_withdrawal"])
            self.assertEqual(form(steam_library="no"), 302)
            self.assertFalse(api.panel(1)["library_withdrawal"])
            self.assertEqual(form(steam_library="yes"), 302)
            self.assertFalse(api.panel(1)["library_withdrawal"])
        self.assertEqual(self.post(lib.OP)[0], 403)
        self.fetch.assert_not_called()

    def test_withdrawal_during_hold(self):
        self.link.reset_mock()
        self.link.side_effect = AssertionError("Withdrawal required a Steam link")
        with patch.dict(os.environ, ALFADOR_STEAM_LIBRARY_ENABLED="false"):
            with patch.object(lib.service, "audit", side_effect=RuntimeError("fixture")):
                with self.assertRaises(RuntimeError):
                    self.save(False)
            self.assertTrue(api.panel(1)["library_withdrawal"])
            self.save(False)
            self.save(False)
            with self.db() as db:
                row = db.execute(lib.CONSENT.select()).mappings().one()
                self.assertFalse(row["enabled"])
                self.assertIsNone(row["generation"])
                self.assertEqual(row["revision"], 2)
        self.assertEqual(self.post(lib.OP)[0], 403)
        self.fetch.assert_not_called()

    def test_recent_join(self):
        for row in self.rows:
            row.pop("playtime_2weeks")
        self.library.update(recent_complete=True, recent={"response":dict(total_count=2, games=[
            dict(appid=1,playtime_2weeks=8),dict(appid=2,playtime_2weeks=200)])})
        answer=self.check("full_recent_join",dict(show="recent"))
        self.assertEqual([g["minutes_two_weeks"] for g in answer["games"]],[200,8])
        self.library["recent"]["response"]["total_count"]=3
        self.check("truncated_recent",status="unavailable")

    def test_denied_after_reapproval(self):
        def replace(_):
            self.save(False)
            self.save(True)
            return self.library
        self.fetch.side_effect=replace
        self.check("reapproved",status="permission_denied",http=403)

    def test_revoked_grant(self):
        def revoke(_):
            with self.db() as db:
                db.execute(lib.update(lib.schema.grants).values(revoked_at=self.now))
            raise TimeoutError
        self.fetch.side_effect=revoke
        self.check("revoked_grant",status="invalid_grant",http=401)

    def test_safe_titles(self):
        for c in ("\u200b", "\u200d", "\u2060", "\u00ad", "\u034f", "\ufeff", "\ufe0f", "\u202e", "\x00"):
            self.assertEqual(lib.clean("Ab"+c+"cd"), "Abcd")
        self.rows[0]["name"]="\u200d"
        self.check("empty_title",status="unavailable")

    def test_bad_counts(self):
        self.library["owned"]["response"]["game_count"] = 99
        self.check("truncated_owned",status="unavailable")
        self.library["owned"]["response"]["game_count"] = 4
        self.rows[2]["playtime_forever"]=False
        self.check("invalid_minutes",status="unavailable")

    def test_numerals(self):
        self.fetch.return_value=visible([game(1,"FINAL FANTASY® XIV"),game(2,"Baldur's Gate III")])
        for term,expected in [("ff14",1),("final fantasy 14",1),("Baldurs Gate 3",2)]:
            r=self.post(lib.OP,dict(search=term))[1]
            self.assertEqual([g["app_id"] for g in r["games"]],[expected])

    def test_no_transport(self):
        self.fetch.side_effect=OSError
        self.check("transport_off",status="unavailable")

    def test_guest_and_public(self):
        for headers in ({"HTTP_AUTHORIZATION": ""}, {"HTTP_COOKIE": "session=example"},
                        {"HTTP_AUTHORIZATION": "Bearer unrelated"}):
            with self.assertRaises(Http404):
                self.post(lib.OP, **headers)
        self.fetch.assert_not_called()


class Provider(SimpleTestCase):
    async def test_recent_only_when_needed(self):
        row = game(1, "Example", 50)
        del row["playtime_2weeks"]
        owned = visible([row])["owned"]
        extra = {"response": {"total_count": 1, "games": [{"appid": 1, "playtime_2weeks": 30}]}}
        with patch.dict(os.environ, ALFADOR_STEAM_LIBRARY_ENABLED="true"), patch.object(
            lib, "request", side_effect=[owned, owned, extra]
        ) as send:
            await lib.fetch("fixture")
            self.assertEqual(send.await_count, 1)
            data = await lib.fetch("fixture", True)
            self.assertEqual(send.await_count, 3)
            self.assertEqual(lib.project(data, lib.options({"show":"recent"}), 100)["games"][0]["minutes_two_weeks"], 30)
            extra["response"]["total_count"] = 2
            with self.assertRaises(ValueError):
                lib.project(data, lib.options({}), 100)

    async def test_disabled(self):
        with patch.dict(os.environ, ALFADOR_STEAM_LIBRARY_ENABLED="false"), patch.object(lib, "request") as send:
            with self.assertRaises(OSError):
                await lib.fetch("fixture")
            send.assert_not_called()

    def test_filter_before_counts(self):
        data = lib.adapt(visible([game(1, "Visible"), dict(game(2, "Hidden"), is_private=True)])["owned"])
        result = lib.project(data, lib.options({}), 100)
        self.assertEqual((result["total_games"], result["unplayed_games"], result["matched"]), (1,1,1))
        self.assertNotIn("Hidden", str(result))
        self.assertEqual(lib.adapt({"response":{"private":True}}), {"visibility":"private"})
        for reply in ({}, {"game_count":1}, {"game_count":False}, {"game_count":0,"private":True}):
            with self.assertRaises((KeyError, ValueError)):
                lib.adapt({"response":reply})

    @patch("app.utils.steam_quota.reserve", new=lambda: None)
    async def test_transport(self):
        import httpx
        class Stream(httpx.AsyncByteStream):
            async def __aiter__(self):
                yield payload
        with patch.dict(os.environ, STEAM_API_KEY="synthetic"), patch.object(
            httpx.AsyncHTTPTransport, "handle_async_request"
        ) as send:
            for status, payload in [(200,b'{"response":{"game_count":0}}'),(302,b'{}'),(429,b'{}'),
                                    (200,b'{"response":{},"response":{}}'),(200,b'bad')]:
                send.return_value = httpx.Response(status, stream=Stream(), headers={"Content-Type":"application/json"})
                if not send.await_count:
                    self.assertEqual((await lib.request("1"*17))["response"]["game_count"], 0)
                    req = send.await_args.args[0]
                    self.assertEqual(req.url.host, "api.steampowered.com")
                    self.assertNotIn("synthetic", str(req.url))
                    self.assertEqual(req.headers["x-webapi-key"], "synthetic")
                else:
                    with self.assertRaises(ValueError):
                        await lib.request("1"*17)
            self.assertEqual(send.await_count, 5)


class Candidate(SimpleTestCase):
    def test_partial_library(self):
        rows = [game(i, f"Example {i}", i, i // 2, 100) for i in range(1, 892)]
        for row in rows[::2]:
            del row["rtime_last_played"]
            del row["playtime_2weeks"]
        data = lib.adapt(visible(rows)["owned"])
        result = lib.project(data, lib.options({"limit": 2}), 110)
        self.assertEqual((result["total_games"], result["matched"]), (891, 891))
        first, second = result["games"]
        self.assertEqual(first["minutes_total"], 891)
        self.assertIsNone(first["last_played"])
        self.assertIsNone(first["minutes_two_weeks"])
        self.assertEqual(second["minutes_two_weeks"], 445)
        self.assertEqual(second["last_played"], lib.stamp(100))
        with self.assertRaises(ValueError):
            lib.project(data, lib.options({"show": "recent"}), 110)

    def test_empty_schema_link_generation_and_recovery(self):
        from sqlalchemy import create_engine
        from sqlalchemy.orm import Session
        from sqlalchemy.schema import CreateTable
        from sqlalchemy.dialects import mysql
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        meta = lib.MetaData()
        users = lib.Table("web_users", meta, lib.Column("id", lib.BigInteger, primary_key=True),
                          lib.Column("steam_id", lib.String(50)))
        meta.create_all(engine)
        lib.schema.steam_links.create(engine)
        self.assertIn("ENGINE=InnoDB", str(CreateTable(lib.CONSENT).compile(dialect=mysql.dialect())))
        lib.CONSENT.create(engine)
        links = lib.schema.steam_links
        sid = "1" * 17
        with Session(engine) as db, patch.dict(os.environ, ALFADOR_STEAM_LIBRARY_ENABLED="true"):
            self.assertIsNone(db.execute(lib.select(lib.CONSENT)).first())
            db.execute(users.insert().values(id=1, steam_id=sid))
            db.execute(links.insert().values(owner_id=1, identity_digest=lib.digest("steam-identity:" + sid),
                                             generation="original"))
            self.assertEqual(lib.binding(db, 1), (None, None, 0))
            db.execute(lib.CONSENT.insert().values(owner_id=1, enabled=True, generation="original", revision=1))
            self.assertEqual(lib.binding(db, 1), (sid, "original", 1))
            db.commit()
            with patch.dict(os.environ, ALFADOR_STEAM_LIBRARY_ENABLED="false"):
                self.assertEqual(lib.binding(db, 1), (None, None, 0))
            self.assertEqual(lib.binding(db, 1), (sid, "original", 1))
            db.execute(links.update().values(generation="replacement"))
            self.assertEqual(lib.binding(db, 1), (None, None, 0))
            db.execute(users.update().values(steam_id=None))
            self.assertIsNone(lib.binding(db, 1)[0])

    def test_legacy_link_initialized_only_by_explicit_opt_in(self):
        from sqlalchemy import create_engine
        from sqlalchemy.orm import Session

        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        users = lib.Table("web_users", lib.MetaData(), lib.Column("id", lib.BigInteger, primary_key=True),
                          lib.Column("steam_id", lib.String(50)))
        links = lib.schema.steam_links
        for table in (users, links, lib.CONSENT):
            table.create(engine)
        self.enterContext(patch.object(lib.service, "account"))
        audit = self.enterContext(patch.object(lib.service, "audit"))
        self.enterContext(patch.dict(os.environ, ALFADOR_STEAM_LIBRARY_ENABLED="true"))
        sid = "1" * 17
        with Session(engine) as db, db.begin():
            db.execute(users.insert().values(id=1, steam_id=sid))
            with self.assertRaises(api.Denied):
                lib.link(db, 1)
            lib.save(db, 1, False)
            with patch.dict(os.environ, ALFADOR_STEAM_LIBRARY_ENABLED="false"), self.assertRaises(api.Denied):
                lib.save(db, 1, True)
            db.execute(users.update().values(steam_id="invalid"))
            with self.assertRaises(api.Denied):
                lib.save(db, 1, True)
            db.execute(users.update().values(steam_id=sid))
            self.assertIsNone(db.execute(lib.select(links)).first())
        audit.side_effect = RuntimeError("audit")
        with self.assertRaises(RuntimeError), Session(engine) as db, db.begin():
            lib.save(db, 1, True)
        audit.side_effect = None
        with Session(engine) as db, db.begin():
            self.assertIsNone(db.execute(lib.select(links)).first())
            self.assertIsNone(db.execute(lib.select(lib.CONSENT)).first())
            lib.save(db, 1, True)
            generation = db.scalar(lib.select(links.c.generation))
            self.assertTrue(generation)
            self.assertEqual(lib.binding(db, 1), (sid, generation, 1))
            db.execute(users.update().values(steam_id="2" * 17))
            with self.assertRaises(api.Denied):
                lib.save(db, 1, True)
            self.assertEqual(db.scalar(lib.select(links.c.generation)), generation)
            self.assertEqual(db.scalar(lib.select(lib.CONSENT.c.revision)), 1)
