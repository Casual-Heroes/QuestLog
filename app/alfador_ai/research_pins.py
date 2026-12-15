"""Operator-only native dependency inventory; never caller-selected paths.

Pin complete application Python plus fixed native data roots, not just a
version label or one manifest. Rehash bytes rather than trusting filesystem
timestamps, which can be coarse. No filesystem inventory is sent
to the model. Registration remains independently disabled.
"""
import hashlib
import json
import os
from pathlib import Path

from .protocol import Denied

ROOT = Path(__file__).resolve().parents[2]
SCHEMA = 'questlog.ai-native-dependencies.v1'
DATA_ROOTS = {
    'elden_ring': ('app/questlog_web/data', 'app/elden_ring/data', 'app/elden_ring_reforged/data', 'app/runtime_data/er_err_regulation',
        'app/runtime_data/er_err_site', 'app/runtime_data/err_combat', 'app/runtime_data/err_map_site'),
    'err': ('app/questlog_web/data', 'app/elden_ring/data', 'app/elden_ring_reforged/data', 'app/runtime_data/er_err_regulation',
        'app/runtime_data/er_err_site', 'app/runtime_data/err_combat', 'app/runtime_data/err_map_site', 'app/runtime_data/err_matched'),
    'ffxiv': ('app/ffxiv/static/data',),
    'elden_ring_convergence': ('app/elden_ring_convergence/data',),
}
FFXIV_QUEST_CATALOG = 'runtime_data/ffxiv/quest-catalog.sqlite3'
FFXIV_QUEST_LINKS = 'app/ffxiv/data/quest_duties.tsv'
FFXIV_QUEST_SOURCE = frozenset({
    'questlog_ffxiv_journeys/__init__.py',
    'questlog_ffxiv_journeys/labels.py',
    'questlog_public_research/admission.py',
    'questlog_public_research/wsgi.py',
})
EXTRA_DATA = {
    'ffxiv': frozenset({FFXIV_QUEST_CATALOG, FFXIV_QUEST_LINKS, 'questlog_ffxiv_journeys/data/en-v1.json'}),
    'elden_ring_convergence': frozenset({
        'app/runtime_data/er_err_site/er-25080141-err-2.3.6.3-complete-site-v7/release.json',
    }),
}
SUFFIXES = ('.json', '.json.gz', '.zip', '.csv')
MAX_FILES = 6000
MAX_BYTES = 4 * 1024**3


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def allowed(game, relative):
    path = Path(relative)
    return (isinstance(relative, str) and not path.is_absolute() and '..' not in path.parts
        and (relative.startswith('app/') and path.suffix == '.py'
             or game == 'ffxiv' and (relative in (FFXIV_QUEST_CATALOG, FFXIV_QUEST_LINKS) or relative in FFXIV_QUEST_SOURCE)
             or (any(relative.startswith(root+'/') for root in DATA_ROOTS.get(game, ()))
                 or relative in EXTRA_DATA.get(game, ())) and relative.endswith(SUFFIXES)))


def checked_path(game, relative):
    if not isinstance(relative, str) or not allowed(game, relative):
        raise Denied('invalid_native_dependency', 503)
    path = ROOT/relative
    if any(p.is_symlink() for p in (path, *path.parents)) or not path.is_file():
        raise Denied('native_dependency_missing', 503)
    return path


def hashed(relative, device, inode, size, mtime, ctime):
    path = ROOT/relative
    value = hashlib.sha256()
    with path.open('rb') as source:
        for chunk in iter(lambda: source.read(1024*1024), b''):
            value.update(chunk)
    after = path.stat()
    if (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns) != (device, inode, size, mtime, ctime):
        raise Denied('native_dependency_changed', 409)
    return value.hexdigest()


def entry(game, relative):
    path = checked_path(game, relative)
    stat = path.stat()
    return {'path': relative, 'bytes': stat.st_size, 'sha256': hashed(relative,
        stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)}


def verify(document):
    if (not isinstance(document, dict) or set(document) != {'schema', 'game', 'version', 'files'}
            or document['schema'] != SCHEMA or document['game'] not in DATA_ROOTS
            or not isinstance(document['files'], list) or not 1 <= len(document['files']) <= MAX_FILES):
        raise Denied('invalid_native_dependency_manifest', 503)
    seen = set(); total = 0
    for expected in document['files']:
        if not isinstance(expected, dict) or set(expected) != {'path', 'bytes', 'sha256'}:
            raise Denied('invalid_native_dependency_manifest', 503)
        if not isinstance(expected['path'], str) or expected['path'] in seen:
            raise Denied('invalid_native_dependency_manifest', 503)
        seen.add(expected['path'])
        actual = entry(document['game'], expected['path'])
        total += actual['bytes']
        if total > MAX_BYTES or actual != expected:
            raise Denied('native_dependency_changed', 409)
    return True


def build(game):
    if game not in DATA_ROOTS:
        raise Denied('native_pin_generator_not_supported', 503)
    # Load the actual native calculator before recording its source/data tree.
    if game in ('elden_ring', 'err'):
        from app.questlog_web.soulslike_database_release import _err_builder_regulation, _vanilla_builder_regulation
        native = (_err_builder_regulation if game == 'err' else _vanilla_builder_regulation)()
        version = str(native['regulation_version'])
    elif game == 'elden_ring_convergence':
        from app.elden_ring_convergence.views import CONVERGENCE_VERSION, calculation_data
        calculation_data()
        version = CONVERGENCE_VERSION
    else:
        from app.ffxiv.quest_directory import record
        from .research_policy import FFXIV_QUEST_RELEASE

        source, unlock = record(71026)
        if source.get('patch') != '7.58' or not unlock or unlock.get('verified_job_unlock', {}).get('job') != 'BST':
            raise Denied('ffxiv_quest_snapshot_mismatch', 409)
        version = FFXIV_QUEST_RELEASE
    paths = {str(p.relative_to(ROOT)) for p in (ROOT/'app').rglob('*.py')
             if '__pycache__' not in p.parts and not p.is_symlink()}
    for relative in DATA_ROOTS[game]:
        base = ROOT/relative
        if not base.is_dir():
            raise Denied('native_dependency_root_missing', 503)
        paths.update(str(p.relative_to(ROOT)) for p in base.rglob('*')
                     if p.is_file() and str(p).endswith(SUFFIXES))
    paths.update(EXTRA_DATA.get(game, ()))
    if game == 'ffxiv':
        paths.update(FFXIV_QUEST_SOURCE)
    document = {'schema': SCHEMA, 'game': game, 'version': version,
        'files': [entry(game, path) for path in sorted(paths)]}
    verify(document)
    data = [item for item in document['files'] if not item['path'].endswith('.py')]
    source = [item for item in document['files'] if item['path'].endswith('.py')]
    return document, {'game': game, 'version': version,
        'data_digest': hashlib.sha256(canonical(data)).hexdigest(),
        'calculator_digest': hashlib.sha256(canonical(source)).hexdigest()}


LOOKUP_OPERATIONS = frozenset({'search', 'record', 'record-data'})
LOOKUP_ROOT = 'app/runtime_data/er_err_site/research-lookup-20261117-v1/'


def public_lookup(game, mode, operation=None):
    """Trusted server-derived purpose; no request may supply its own file scope."""
    return (game in {'elden_ring', 'err'} and mode == 'public'
            and (operation is None or operation in LOOKUP_OPERATIONS))


def scoped_manifest(game, manifests, lookup=False):
    full = [doc for kind, doc in manifests if kind == 'full']
    if len(full) != 1:
        raise Denied('native_dependency_inventory_required', 503)
    if not lookup:return full[0]
    projected = [doc for kind, doc in manifests if kind == 'lookup']
    if len(projected) != 1 or game not in {'elden_ring', 'err'}:
        raise Denied('lookup_dependency_inventory_required', 503)
    source = full[0]
    selected = projected[0]
    if game == 'err':
        # The release registry selects the data pair. Both are fixed reviewed
        # roots so rolling back can restore the previous exact manifest.
        prefix = 'app/runtime_data/er_err_site/research-lookup-err-23101-skills-v1/err/'
        parity = 'app/runtime_data/er_err_site/research-lookup-err-23101-parity-v1/err/'
        if any(item['path'] in {parity + 'index.json', parity + 'records.json'}
               for item in source['files']):
            prefix = parity
        if source['version'] == '2.3.11.3':
            prefix = 'app/runtime_data/er_err_site/research-lookup-err-23113-v1/err/'
    else:
        prefix = LOOKUP_ROOT + game + '/'
    expected = [f for f in source['files']
                if f['path'].endswith('.py') or f['path'] in {prefix+'index.json', prefix+'records.json'}]
    if (set(selected) != {'schema', 'game', 'version', 'files'}
            or selected['schema'] != SCHEMA or selected['game'] != game
            or selected['version'] != source['version']
            or selected['files'] != expected
            or {f['path'] for f in expected if not f['path'].endswith('.py')}
               != {prefix+'index.json', prefix+'records.json'}):
        raise Denied('invalid_lookup_dependency_manifest', 503)
    return selected


def install_worker_guard(db, game, lookup=False):
    """A spawned worker may not silently load a new unpinned native artifact.

    The parent verifies bytes on admission/final release. This guard binds actual
    file opens to that inventory, including settings-directed paths. Standard
    Python dependencies and OS trust stores are outside this game-data guard.
    """
    import sys
    from sqlalchemy import select
    from . import research_sessions_schema as s
    row = db.execute(select(s.releases.c.document_json).where(s.releases.c.game == game)).scalar_one()
    pin = json.loads(row)
    paths = set()
    manifests = []
    for artifact in pin['files']:
        relative = artifact['path']
        name = Path(relative).name
        kind = ('full' if name.startswith('research-native-dependencies-') else
                'lookup' if name.startswith('research-native-lookup-') else None)
        if kind is not None:
            path = ROOT/relative
            raw = path.read_bytes()
            if hashlib.sha256(raw).hexdigest() != artifact['sha256']:
                raise Denied('release_changed', 409)
            manifests.append((kind, json.loads(raw)))
            paths.add(str(path))
    manifest = scoped_manifest(game, manifests, lookup)
    paths.update(str(ROOT/item['path']) for item in manifest['files'])

    def opened(event, arguments):
        if event == 'sqlite3.connect' and game == 'ffxiv':
            expected = ROOT / FFXIV_QUEST_CATALOG
            if arguments[0] != expected.as_uri() + '?mode=ro' or str(expected) not in paths:
                raise Denied('unverified_native_dependency', 503)
            return
        if event != 'open' or not isinstance(arguments[0], (str, bytes, os.PathLike)):
            return
        path = os.fsdecode(arguments[0])
        absolute = os.path.abspath(path)
        is_native = absolute.startswith(str(ROOT/'app')+'/')
        external_data = absolute.startswith(('/mnt/', '/srv/')) and not absolute.startswith(str(ROOT/'chwebsiteprj')+'/')
        quest_links = game == 'ffxiv' and absolute == str(ROOT / FFXIV_QUEST_LINKS)
        if not quest_links and (not (is_native or external_data) or not absolute.endswith(('.py', *SUFFIXES))):
            return
        if absolute not in paths:
            raise Denied('unverified_native_dependency', 503)

    sys.addaudithook(opened)
