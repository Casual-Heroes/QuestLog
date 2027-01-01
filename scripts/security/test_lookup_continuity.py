"""Offline four-game release verification using synthetic files and SQLite."""
from contextlib import nullcontext, redirect_stdout, redirect_stderr
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from sqlalchemy import create_engine, update

from app.alfador_ai import research_adapters as adapters, research_pins as pins
from app.alfador_ai import research_sessions_schema as schema

SCRIPT = Path(__file__).resolve().parents[2] / "deploy/bin/check-alfador-lookup-continuity.py"
spec = spec_from_file_location("lookup_gate", SCRIPT)
gate = module_from_spec(spec)
spec.loader.exec_module(gate)


class LookupGateTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.refs = self.root / "calls.json"
        self.documents = {}
        self.calls = {}
        self.output = self.enterContext(redirect_stdout(StringIO()))
        self.enterContext(redirect_stderr(self.output))
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        for table in (schema.sessions, schema.calls, schema.releases):
            table.create(engine)
        self.db = self.enterContext(engine.begin())
        self.enterContext(patch.object(gate, "read_only_connection",
                                      return_value=nullcontext(self.db)))
        for game in gate.GAMES:
            self.documents[game] = self.release(game)
            self.add_receipts(game)
        self.refs.write_text(json.dumps(self.calls))

    def write_pin(self, name, content):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return dict(path=name, sha256=sha256(content).hexdigest())

    def release(self, game, *, shared_path=None):
        entries = [self.write_pin(f"app/{game}.py", b"# fixture")]
        if shared_path is not None:
            entries.append(dict(path=shared_path, sha256=sha256((self.root / shared_path).read_bytes()).hexdigest()))
        lookup = pins.public_lookup(game, "public")
        if lookup:
            prefix = (pins.LOOKUP_ROOT + game if game == "elden_ring" else
                      "app/runtime_data/er_err_site/research-lookup-err-23101-skills-v1/err")
            entries.extend(self.write_pin(f"{prefix}/{name}.json", b"{}") for name in ("index", "records"))
        for entry in entries:
            entry["bytes"] = (self.root / entry["path"]).stat().st_size
        manifest = json.dumps(dict(schema=pins.SCHEMA, game=game, version="fixture", files=entries)).encode()
        files = [self.write_pin(f"app/research-native-dependencies-{game}.json", manifest)]
        if lookup:
            files.append(self.write_pin(f"app/research-native-lookup-{game}.json", manifest))
        return json.dumps(dict(game=game, version="fixture", data_digest="a"*64,
                               calculator_digest="b"*64, files=files))

    def add_receipts(self, game):
        document = self.documents[game]
        self.db.execute(schema.releases.insert().values(game=game, document_json=document))
        self.db.execute(schema.sessions.insert().values(
            id=game, owner_id=7, grant_id=game, device_id="fixture", subject_id="fixture",
            game=game, mode="public", release_json=document, resources_json="[]", status="active",
            request_key=game, request_digest="a"*64, created_at=100, last_activity_at=104,
            absolute_expires_at=150, call_count=2, response_bytes=1))
        self.calls[game] = dict(session_id=game, search_call_key="first", record_call_key="second")
        if game == "ffxiv":
            hit = dict(row_id=71026, verified_job_unlock={"job": "BST"})
            pair = [("ffxiv-game-search", dict(data=dict(results=[hit]))),
                    ("ffxiv-game-record", dict(data=dict(row_id=71026, name="Strangers in the Wood")))]
        else:
            edition = {"elden_ring": "elden-ring", "err": "elden-ring-reforged",
                       "elden_ring_convergence": "elden-ring-convergence"}[game]
            hit = dict(record_id="weapon", name="Greatsword", canonical_url=f"/{edition}/weapon/")
            pair = [("search", dict(results=[hit])), ("record", dict(record=hit))]
        for index, (operation, data) in enumerate(pair):
            key = ("first", "second")[index]
            reply = dict(game=game, session_id=game, call_key=key, operation=operation,
                         release=dict(binding_digest=adapters.digest(json.loads(document))), data=data)
            self.db.execute(schema.calls.insert().values(
                session_id=game, key=key, request_digest="b"*64, status="complete",
                created_at=100+2*index, completed_at=101+2*index, reply_json=json.dumps(reply)))

    def verify(self, after=100):
        return gate.verify_core_receipts(self.documents, self.refs, after)

    def test_all_four_games_and_changed_pin(self):
        self.assertTrue(gate.validate_registry_games(self.documents))
        self.assertTrue(gate.validate_release_files(self.root, self.documents))
        self.assertEqual(gate.live_registry(), self.documents)
        self.assertTrue(self.verify())
        (self.root / "app/ffxiv.py").write_bytes(b"changed")
        self.assertFalse(gate.validate_release_files(self.root, self.documents))

    def test_shared_site_change_blocks_all_four_games(self):
        shared = "app/questlog_web/views_pages.py"
        self.write_pin(shared, b"# layout A")

        def registry():
            return {game: self.release(game, shared_path=shared) for game in gate.GAMES}

        old = registry()
        self.assertEqual(sum(len(json.loads(raw)["files"]) for raw in old.values()), 6)
        self.assertTrue(gate.validate_release_files(self.root, old))
        page = self.root / shared
        redesigned = b"# layout B"  # same byte count, different digest
        page.write_bytes(redesigned)
        self.assertFalse(gate.validate_release_files(self.root, old))
        for game in gate.GAMES:
            self.assertIn(f"FAIL {game}: native_dependency_changed", self.output.getvalue())
        self.assertTrue(gate.validate_release_files(self.root, registry()))
        self.assertEqual(page.read_bytes(), redesigned)

    def test_missing_game_or_inventory(self):
        self.assertFalse(gate.validate_registry_games({}))
        for bad in ("{", "[]", '{"game":"ffxiv","files":[]}'):
            self.assertFalse(gate.validate_registry_games(dict(self.documents, ffxiv=bad)))

    def test_missing_lookup_file(self):
        (self.root / "app/research-native-lookup-err.json").unlink()
        self.assertFalse(gate.validate_release_files(self.root, self.documents))

    def test_stale_or_incomplete_calls(self):
        self.assertFalse(self.verify(101))
        self.db.execute(update(schema.calls).where(schema.calls.c.key == "second").values(completed_at=None))
        self.assertFalse(self.verify())

    def test_wrong_game_and_private_session(self):
        self.db.execute(update(schema.sessions).where(schema.sessions.c.id == "err").values(mode="private"))
        self.assertFalse(self.verify())
        self.db.execute(update(schema.sessions).where(schema.sessions.c.id == "err").values(mode="public"))
        self.assertTrue(self.verify())
        self.calls["err"]["session_id"] = "elden_ring"
        self.refs.write_text(json.dumps(self.calls))
        self.assertFalse(self.verify())

    def test_wrong_receipt_identity_release_or_record(self):
        call = schema.calls
        where = (call.c.session_id == "ffxiv") & (call.c.key == "second")
        original = self.db.scalar(call.select().with_only_columns(call.c.reply_json).where(where))
        for field, value in (("call_key", "other"), ("release", {"binding_digest": "x"}),
                             ("data", {"data": {"row_id": 1, "name": "Strangers in the Wood"}})):
            reply = json.loads(original)
            reply[field] = value
            self.db.execute(update(call).where(where).values(reply_json=json.dumps(reply)))
            self.assertFalse(self.verify(), field)

    def test_world_guard_refuses_introspection_drift(self):
        from questlog_ffxiv_world import release

        document = json.loads((SCRIPT.parents[2] / gate.WORLD_RELEASE).read_bytes())
        self.assertEqual(release.fingerprint(document), gate.WORLD_DIGEST)
        self.write_pin(str(gate.WORLD_RELEASE), json.dumps(document).encode())
        for name, digest in document["code"].items():
            data = (SCRIPT.parents[2] / name).read_bytes()
            self.assertEqual(sha256(data).hexdigest(), digest, name)
            self.write_pin(name, data)
        # The SQLite fixtures are exercised separately during archive verification.
        with patch.object(release, "_load") as load, patch.object(release, "path", wraps=release.path) as path:
            self.assertFalse(gate.validate_world(self.root))
            self.assertTrue(path.call_args.args[1])  # reached the missing data file
            self.write_pin("app/alfador_ai/introspection_wsgi.py", b"# drift")
            self.assertFalse(gate.validate_world(self.root))
            self.assertEqual(path.call_args.args, ("app/alfador_ai/introspection_wsgi.py",))
            load.assert_not_called()

    def test_pre_cutover_cli_uses_only_the_extracted_tree(self):
        registry = self.root / "registry.json"
        registry.write_text(json.dumps(self.documents))
        args = [str(SCRIPT), "--registry", str(registry), "--pre-cutover-root", str(self.root)]
        with (patch("sys.argv", args), patch.object(gate, "setup"),
              patch.object(gate, "read_only_connection") as live):
            with self.assertRaises(SystemExit):
                gate.main()  # public pins alone cannot satisfy the world gate
            world = self.enterContext(patch.object(gate, "validate_world", return_value=True))
            gate.main()
            world.assert_called_once_with(self.root.resolve())
            (self.root / "app/elden_ring.py").unlink()
            with self.assertRaises(SystemExit) as error:
                gate.main()
            self.assertEqual(error.exception.code, 1)
            live.assert_not_called()

    def test_missing_receipts_and_activation_time(self):
        self.refs.write_text("{}")
        with self.assertRaises(SystemExit):
            self.verify()
        for args in (["--core-receipts", "fixture"],
                     ["--registry", "fixture", "--core-receipts", "fixture"],
                     ["--after", "100"]):
            with patch("sys.argv", [str(SCRIPT), *args]), self.assertRaises(SystemExit) as error:
                gate.main()
            self.assertEqual(error.exception.code, 2)

    def test_registry_changed(self):
        self.db.execute(update(schema.releases).values(document_json="{}"))
        with self.assertRaises(SystemExit):
            self.verify()

    def test_reused_call_reference(self):
        self.calls["err"]["record_call_key"] = "first"
        self.refs.write_text(json.dumps(self.calls))
        self.assertFalse(self.verify())


class ReadOnlyTests(TestCase):
    def test_read_only_transaction_precedes_reads(self):
        with patch("app.alfador_tracker.database.engine") as engine:
            connection = engine.return_value.connect.return_value.__enter__.return_value
            with gate.read_only_connection() as db:
                self.assertIs(db, connection)
                connection.exec_driver_sql.assert_called_once_with("START TRANSACTION READ ONLY")


class WorkerIsolationTests(TestCase):
    def test_weapon_lookup_uses_local_build_tables_and_restores_session(self):
        from app.corvus_gateway import public_builds

        def probe(pipe, parent_pid, owner, row, operation, arguments):
            self.assertEqual(public_builds.public_build_rows(row["game"]), [])

        documents = {game: "{}" for game in gate.GAMES}
        with (patch.object(gate, "setup"),
              patch("django.core.cache.cache"),
              patch("app.alfador_ai.research_compute._native_worker", side_effect=probe) as native,
              patch.object(public_builds, "get_db_session", side_effect=AssertionError("external database")) as external):
            for game in ("elden_ring", "err"):
                gate.worker(None, 1, {"game": game}, "search", {"query": "Greatsword"}, documents)
                self.assertIs(public_builds.get_db_session, external)
            self.assertEqual(native.call_count, 2)
            external.assert_not_called()
