"""Exercise real release validation with synthetic grants and an in-memory registry."""
import json
from pathlib import Path
import sys
from unittest.mock import patch
from uuid import uuid4

import django
from django.conf import settings


def main() -> None:
    settings.LOGGING_CONFIG = None
    django.setup()
    from app.alfador_ai import research_wsgi
    from questlog_ffxiv_world import broker_wsgi
    from questlog_public_research import wsgi
    from questlog_public_research.tests import PublicAdmissionTests, admission, s

    for module in (broker_wsgi, research_wsgi, wsgi):
        assert Path(module.__file__).resolve().is_relative_to(Path.cwd())
    assert all(callable(entry) for entry in (
        broker_wsgi.application, broker_wsgi.control_application,
        research_wsgi.application, wsgi.control_application,
    ))
    print("PASS four service entry points inside release")
    actual = admission.adapters.release
    docs = json.loads((Path(sys.argv[1]) / "registry-after.json").read_bytes())
    for game in docs:
        test = PublicAdmissionTests("test_public_starts_active_without_browser_or_resources")
        try:
            test.setUp()
            with patch.object(admission.adapters, "release", actual):
                with test.db() as db:
                    assert db.bind.dialect.name == "sqlite"
                    db.execute(s.releases.insert(), [
                        dict(game=k, document_json=v) for k, v in docs.items()
                    ])
                row = test.auto({"game": game, "request_key": str(uuid4())})
                assert row["mode"] == "public" and row["status"] == "active"
                assert row["resources"] == []
                print("PASS public admission", game, flush=True)
                if game == "ffxiv":
                    with test.db() as db:
                        manifest = admission.descriptor(db)
                    assert manifest["enabled"] and manifest["schema_installed"]
                    assert set(docs) <= set(manifest["games"])
                    assert {op for op in manifest["operations"] if op.startswith("ffxiv-")} == {
                        "ffxiv-game-search", "ffxiv-game-record"
                    }
                    print("PASS both FFXIV discovery operations")
        finally:
            test.doCleanups()


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Assertions required")
    main()
