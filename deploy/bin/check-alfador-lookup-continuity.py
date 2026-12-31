#!/usr/bin/env python3
"""Check current public research pins and guarded search-to-record reads."""
from argparse import ArgumentParser
from contextlib import contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
from time import time
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
GAMES = ('elden_ring', 'err', 'elden_ring_convergence', 'ffxiv')
sys.path.insert(0, str(ROOT))


def setup():
    os.environ['DJANGO_SETTINGS_MODULE'] = 'casualsite.settings'
    from django.conf import settings
    settings.LOGGING_CONFIG = None
    settings.CACHES = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}}
    import django
    django.setup()


@contextmanager
def fixture(documents, *, create_user=False):
    from sqlalchemy import BigInteger, Boolean, Column, MetaData, String, Table, create_engine
    from sqlalchemy.orm import Session
    from app.alfador_ai.research_sessions_schema import releases

    database = create_engine('sqlite://')
    try:
        releases.create(database)
        with database.connect() as connection, Session(connection) as db, db.begin():
            db.execute(releases.insert(), [
                {'game': game, 'document_json': document} for game, document in documents.items()
            ])
            if create_user:
                users = Table('web_users', MetaData(), Column('id', BigInteger, primary_key=True), *(
                    Column(name, Boolean, nullable=False)
                    for name in ('is_vip', 'is_mod', 'is_admin', 'is_banned', 'is_disabled')))
                users.create(db.connection())
                # Static weapon searches also query the public build projection.
                # Keep its visibility query intact, using empty synthetic tables.
                for name in ("sl_er_builds", "sl_err_builds"):
                    Table(name, users.metadata, Column("id", BigInteger, primary_key=True),
                          Column("name", String), Column("is_public", Boolean),
                          Column("user_id", BigInteger)).create(db.connection())
                db.execute(users.insert().values(id=7, is_vip=True, is_mod=False, is_admin=False,
                                                is_banned=False, is_disabled=False))
            yield db
    finally:
        database.dispose()


def worker(pipe, parent_pid, row, operation, arguments, documents):
    setup()
    from django.core.cache import cache
    from app.alfador_ai.research_compute import _native_worker
    from app.questlog_web import hub_access

    cache.set(hub_access.CACHE_KEY, hub_access._default_policy(), timeout=None)
    with fixture(documents, create_user=True) as db:
        @contextmanager
        def isolated_session():
            yield db

        with (patch('app.alfador_tracker.database.session', isolated_session),
              patch('app.corvus_gateway.public_builds.get_db_session', isolated_session)):
            _native_worker(pipe, parent_pid, 7, row, operation, arguments)


def check(game, documents):
    from app.alfador_ai import research_adapters as adapters
    from app.alfador_ai.research_broker import WORK_SECONDS
    from app.alfador_ai.research_compute import run_process
    from app.alfador_ai.research_pins import public_lookup

    with fixture(documents) as db:
        binding = adapters.release(db, game)
        if public_lookup(game, 'public'):
            adapters.release(db, game, lookup=True)
    now = int(time())
    row = {'game': game, 'mode': 'public', 'resources_json': '[]', 'owner_id': 7,
           'status': 'active', 'release_json': json.dumps(binding),
           'last_activity_at': now, 'absolute_expires_at': now + 120}

    def read(operation, arguments):
        return run_process(worker, (row, operation, arguments, documents), WORK_SECONDS)

    if game == 'ffxiv':
        for query in ('Beastmaster', 'Strangers in the Wood'):
            found = read('ffxiv-game-search', {'kind': 'quest', 'query': query, 'limit': 3})['data']['results'][0]
            assert found['row_id'] == 71026 and found['verified_job_unlock']['job'] == 'BST'
        first = read('ffxiv-game-record', {'kind': 'quest', 'row_id': found['row_id']})['data']
        assert first['prerequisites'][0]['id'] == 70058
        successor = first['next_quests'][0]['id']
        second = read('ffxiv-game-record', {'kind': 'quest', 'row_id': successor})['data']
        assert (first['name'], second['row_id'], second['name']) == ('Strangers in the Wood', 71027, 'The Wilds Call')
        print('PASS ffxiv Beastmaster search, starter and successor', flush=True)
        return

    found = read('search', {'query': 'Greatsword', 'category': 'weapons', 'limit': 5})['results']
    matches = [entry for entry in found if entry['name'].casefold() == 'greatsword']
    assert len(matches) == 1, f'{game}: expected one named Greatsword'
    hit = matches[0]
    record = read('record', {'record_id': hit['record_id']})['record']
    edition = {'elden_ring': 'elden-ring', 'err': 'elden-ring-reforged',
               'elden_ring_convergence': 'elden-ring-convergence'}[game]
    assert record['name'] == 'Greatsword' and record['canonical_url'] == hit['canonical_url']
    assert f'/{edition}/' in record['canonical_url']
    print(f'PASS {game} exact Greatsword search and detail', flush=True)


def report_pin_drift(game, raw_document):
    from app.alfador_ai import research_pins as pins
    from app.alfador_ai.protocol import Denied

    affected = set()
    for reference in json.loads(raw_document)['files']:
        name = Path(reference['path']).name
        if not name.startswith(('research-native-dependencies-', 'research-native-lookup-')):
            continue
        path = ROOT / reference['path']
        if (not path.resolve().is_relative_to(ROOT / 'app') or path.suffix != '.json'
                or any(item.is_symlink() for item in (path, *path.parents))
                or path.stat().st_size > 16 * 1024 * 1024):
            continue
        content = path.read_bytes()
        if sha256(content).hexdigest() != reference['sha256']:
            continue
        for expected in json.loads(content)['files']:
            try:
                if pins.entry(game, expected['path']) != expected:
                    affected.add(expected['path'])
            except Denied:
                affected.add(expected['path'])
    for path in sorted(affected):
        print(f'  pinned dependency differs: {path}', file=sys.stderr, flush=True)


WORLD_DIGEST = '48cdd7488511ce35af6505ec8d75c1382afead1e9705a191d31511ca47d4a075'
WORLD_RELEASE = Path('deploy/ffxiv-journeys/world-release.json')


def validate_world(root: Path) -> bool:
    """Verify the separate Core world contract against this tree, offline."""
    from questlog_ffxiv_world import release

    try:
        path = root / WORLD_RELEASE
        if path.resolve(strict=True) != path:
            raise ValueError('unexpected world release path')
        document = json.loads(path.read_bytes())
        if release.fingerprint(document) != WORLD_DIGEST:
            raise ValueError('unexpected world release')
        # The broker cache key contains the document but not the filesystem root.
        with patch.object(release, 'ROOT', root):
            release._load.cache_clear()
            try:
                release.check(document)
            finally:
                release._load.cache_clear()
    except (OSError, ValueError, TypeError, KeyError) as error:
        print(f'FAIL FFXIV world release: {type(error).__name__}', file=sys.stderr)
        return False
    print('PASS FFXIV world source, catalog, mappings and quest starts', flush=True)
    return True


def validate_release_files(root, documents):
    """Validate the candidate's files in its extracted tree, without a live switch."""
    from app.alfador_ai import research_adapters as adapters, research_pins as pins
    from app.alfador_ai.protocol import Denied

    failed = False
    with fixture(documents) as db, patch.object(adapters, 'ROOT', root), patch.object(pins, 'ROOT', root):
        for game in GAMES:
            try:
                adapters.release(db, game)
                if pins.public_lookup(game, 'public'):
                    adapters.release(db, game, lookup=True)
            except (Denied, OSError) as error:
                failed = True
                print(f'FAIL {game}: {getattr(error, "code", type(error).__name__)}',
                      file=sys.stderr, flush=True)
            else:
                print(f'PASS {game} candidate deployment files and pins', flush=True)
    return not failed


@contextmanager
def read_only_connection():
    """Owner-approved fixed transaction control. All reads use SQLAlchemy."""
    from app.alfador_tracker.database import engine

    with engine().connect() as db:
        db.exec_driver_sql('START TRANSACTION READ ONLY')
        yield db


def live_registry() -> dict[str, str]:
    from sqlalchemy import select
    from app.alfador_ai.research_sessions_schema import releases
    with read_only_connection() as db:
        return dict(db.execute(select(releases.c.game, releases.c.document_json)).tuples().all())


def matching_core_result(game, search, record):
    """Validate exact search-to-record identity without exposing receipt contents."""
    if game == 'ffxiv':
        if (search['operation'], record['operation']) != ('ffxiv-game-search', 'ffxiv-game-record'):
            return False
        hits = search['data']['data']['results']
        detail = record['data']['data']
        return (
            any(hit['row_id'] == 71026 and hit.get('verified_job_unlock', {}).get('job') == 'BST' for hit in hits)
            and detail['row_id'] == 71026
            and detail['name'] == 'Strangers in the Wood'
        )

    if search['operation'] != 'search' or record['operation'] not in ('record', 'record-data'):
        return False
    edition = {'elden_ring': 'elden-ring', 'err': 'elden-ring-reforged',
               'elden_ring_convergence': 'elden-ring-convergence'}[game]
    hits = [hit for hit in search['data']['results']
            if hit['name'] == 'Greatsword' and f'/{edition}/' in hit['canonical_url']]
    if record['operation'] == 'record-data':
        return any(hit['record_id'] == record['data']['record_id'] for hit in hits)
    detail = record['data']['record']
    return detail['name'] == 'Greatsword' and any(
        hit['canonical_url'] == detail['canonical_url']
        and hit['record_id'] == detail['record_id'] for hit in hits
    )


def verify_core_receipts(documents, receipt_path, after):
    """Read Core-supplied call references against current successful server receipts."""
    from sqlalchemy import select
    from app.alfador_ai import research_adapters as adapters, research_sessions_schema as schema

    keys = json.loads(receipt_path.read_bytes())
    if not isinstance(keys, dict) or set(keys) != set(GAMES):
        raise SystemExit('Core receipt references are required for all four games')
    fields = {'session_id', 'search_call_key', 'record_call_key'}
    passed = True
    with read_only_connection() as db:
        current = dict(db.execute(select(schema.releases.c.game, schema.releases.c.document_json)).tuples().all())
        if current != documents:
            raise SystemExit('Live research registry changed during verification')
        for game in GAMES:
            refs = keys[game]
            valid = False
            if isinstance(refs, dict) and set(refs) == fields and all(
                isinstance(value, str) and 0 < len(value) <= (64 if key == 'session_id' else 36)
                for key, value in refs.items()
            ) and refs['search_call_key'] != refs['record_call_key']:
                session = schema.sessions
                call = schema.calls
                rows = db.execute(select(call.c.key, call.c.created_at, call.c.completed_at, call.c.reply_json)
                    .select_from(call.join(session, call.c.session_id == session.c.id))
                    .where(session.c.id == refs['session_id'], session.c.game == game,
                           session.c.mode == 'public', call.c.status == 'complete',
                           call.c.created_at >= after,
                           call.c.key.in_((refs['search_call_key'], refs['record_call_key']))
                           )).mappings().all()
                found = {row['key']: row for row in rows}
                if len(found) == 2:
                    first, second = (found[refs[key]] for key in ('search_call_key', 'record_call_key'))
                    try:
                        search, record = json.loads(first['reply_json']), json.loads(second['reply_json'])
                        binding = adapters.digest(json.loads(documents[game]))
                        valid = (
                            first['created_at'] <= first['completed_at'] <= second['created_at']
                            <= second['completed_at'] <= int(time())
                            and all(reply['game'] == game and reply['session_id'] == refs['session_id']
                                    and reply['call_key'] == call_row['key']
                                    for reply, call_row in ((search, first), (record, second)))
                            and search['release']['binding_digest'] == record['release']['binding_digest'] == binding
                            and matching_core_result(game, search, record)
                        )
                    except (KeyError, TypeError, ValueError, AttributeError):
                        valid = False
            if valid:
                print(f'PASS {game} live Core search and record receipts', flush=True)
            else:
                print(f'FAIL {game}: missing or mismatched post-cutover Core search and record',
                      file=sys.stderr, flush=True)
                passed = False
    return passed


def main():
    if not __debug__:
        raise SystemExit("Run with Python assertions enabled")
    options = ArgumentParser(description=__doc__)
    options.add_argument('--registry', type=Path, help='Reviewed candidate game-to-document JSON inventory')
    phase = options.add_mutually_exclusive_group()
    phase.add_argument('--pre-cutover-root', type=Path, help='Extracted candidate release tree to check before traffic switches')
    phase.add_argument('--core-receipts', type=Path, help='Protected Core search and record references for post-cutover')
    options.add_argument('--after', type=int, help='Earliest Unix timestamp for the post-cutover Core calls')
    args = options.parse_args()
    if (args.pre_cutover_root or args.core_receipts) and not args.registry:
        options.error('A reviewed --registry is required for deployment verification')
    if args.core_receipts and (args.after is None or args.after <= 0 or args.after > int(time())):
        options.error('--core-receipts requires a valid --after activation timestamp')
    if args.after is not None and not args.core_receipts:
        options.error('--after requires --core-receipts')

    setup()
    if args.pre_cutover_root:
        documents = json.loads(args.registry.read_bytes())
        if not validate_registry_games(documents):
            raise SystemExit('Expected all four public research registry rows')
        candidate = args.pre_cutover_root.resolve(strict=True)
        if not validate_world(candidate) or not validate_release_files(candidate, documents):
            raise SystemExit(1)
        return

    documents = live_registry() if args.registry is None or args.core_receipts else json.loads(args.registry.read_bytes())
    if not validate_registry_games(documents):
        raise SystemExit('Expected all four public research registry rows')
    if args.core_receipts and documents != json.loads(args.registry.read_bytes()):
        raise SystemExit('Live registry does not match the reviewed release')
    from app.alfador_ai.protocol import Denied

    failed = False
    for game in GAMES:
        try:
            check(game, documents)
        except Denied as error:
            failed = True
            print(f'FAIL {game}: {error.code}', file=sys.stderr, flush=True)
            if error.code == 'native_dependency_changed':
                report_pin_drift(game, documents[game])
    if failed:
        raise SystemExit(1)
    if args.core_receipts and not validate_world(ROOT):
        raise SystemExit(1)
    if args.core_receipts and not verify_core_receipts(documents, args.core_receipts, args.after):
        raise SystemExit(1)


def validate_registry_games(documents):
    if not isinstance(documents, dict) or set(documents) != set(GAMES):
        return False
    for game, raw in documents.items():
        if not isinstance(raw, str):
            return False
        try:
            document = json.loads(raw)
        except ValueError:
            return False
        if not isinstance(document, dict) or document.get('game') != game:
            return False
        files = document.get('files')
        if not isinstance(files, list) or not any(
            isinstance(entry, dict) and isinstance(entry.get('path'), str)
            and Path(entry['path']).name.startswith('research-native-dependencies-')
            for entry in files
        ):
            return False
    return True


if __name__ == '__main__':
    main()
