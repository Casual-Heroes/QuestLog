"""Offline immutable SQLite projection with fixed typed queries and bounded results."""
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile
from contextlib import closing
from urllib.parse import quote

from jsonschema import Draft202012Validator
from .contracts import KINDS, record_schema

MAX_INPUT = 256 * 1024 * 1024
MAX_LINE = 32768
MAX_RESULT = 16384


class WorldError(ValueError):
    pass


def require(value, reason):
    if not value:
        raise WorldError(reason)


def digest(path):
    value = hashlib.sha256()
    with Path(path).open('rb') as source:
        for chunk in iter(lambda:source.read(1024*1024), b''):
            value.update(chunk)
    return value.hexdigest()


def decode(raw):
    def pairs(items):
        result = {}
        for key,value in items:
            require(key not in result, 'duplicate_field')
            result[key] = value
        return result
    try:
        return json.loads(raw, object_pairs_hook=pairs,
            parse_constant=lambda _:(_ for _ in ()).throw(WorldError('non_finite_number')))
    except (UnicodeError, json.JSONDecodeError, RecursionError):
        raise WorldError('invalid_reference_json') from None


def build(source, destination, *, expected_sha256, release, game_version, language):
    """Explicit local export import. No guessed paths, sheet scans or activation."""
    source, destination = Path(source), Path(destination)
    require(source.is_file() and not source.is_symlink(), 'regular_source_required')
    require(source.stat().st_size <= MAX_INPUT, 'reference_input_too_large')
    require(re.fullmatch(r'[a-f0-9]{64}', expected_sha256 or '') is not None, 'expected_sha256_required')
    for value in (release, game_version):
        require(isinstance(value,str) and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,79}',value) is not None, 'invalid_release')
    require(isinstance(language,str) and re.fullmatch(r'[A-Za-z_-]{1,24}',language) is not None, 'invalid_language')
    require(destination.suffix == '.sqlite' and destination.parent.is_dir()
            and not destination.exists() and not destination.is_symlink(), 'new_index_destination_required')
    validators = {kind:Draft202012Validator(record_schema(kind)) for kind in KINDS}
    descriptor, temporary_name = tempfile.mkstemp(prefix='.ffxiv-world-', suffix='.partial', dir=destination.parent)
    os.close(descriptor)
    temporary = Path(temporary_name)
    counts = {kind:0 for kind in KINDS}
    hashed = hashlib.sha256()
    connection = None
    try:
        connection = sqlite3.connect(temporary)
        connection.executescript('CREATE TABLE meta (id INTEGER PRIMARY KEY CHECK(id=1), document TEXT NOT NULL);'
            'CREATE TABLE records(kind TEXT NOT NULL,row_id INTEGER NOT NULL,label TEXT NOT NULL,search_text TEXT NOT NULL,'
            'document TEXT NOT NULL,PRIMARY KEY(kind,row_id));'
            'CREATE INDEX reference_search ON records(kind,label,row_id);')
        with source.open('rb') as incoming, connection:
            total = 0
            while True:
                raw = incoming.readline(MAX_LINE+1)
                if not raw:
                    break
                total += len(raw)
                require(len(raw) <= MAX_LINE and total <= MAX_INPUT, 'reference_input_too_large')
                hashed.update(raw)
                envelope = decode(raw)
                require(isinstance(envelope,dict) and set(envelope) == {'kind','record'}, 'invalid_reference_envelope')
                kind = envelope['kind']
                require(isinstance(kind,str) and kind in validators, 'unsupported_reference_kind')
                row = envelope['record']
                require(validators[kind].is_valid(row), 'invalid_reference_fields')
                require(row['language'] == language, 'mixed_language')
                label = (row.get('title') if kind == 'quest' else row.get('name')) or ''
                encoded = json.dumps(row,sort_keys=True,separators=(',',':'),ensure_ascii=False)
                require(len(encoded.encode()) <= MAX_RESULT, 'reference_record_too_large')
                try:
                    connection.execute('INSERT INTO records VALUES(?,?,?,?,?)',
                        (kind,row['row_id'],label,label.casefold(),encoded))
                except sqlite3.IntegrityError:
                    raise WorldError('duplicate_reference_identity') from None
                counts[kind] += 1
            require(hashed.hexdigest() == expected_sha256, 'source_hash_mismatch')
            metadata = {'schema':'questlog.ffxiv-world-release.v1', 'release':release,
                'game_version':game_version, 'language':language, 'source_sha256':expected_sha256,
                'counts':counts, 'source_kind':'installed_client_sheet_projection',
                'coverage':{kind:'partial_unverified' for kind in KINDS},
                'personal_progress':False, 'live_world_state':False,
                'native_values_live_verified':False, 'quest_work_mapping_verified':False,
                'npc_target_mapping_verified':False, 'rare_duration_units_verified':False}
            connection.execute('INSERT INTO meta VALUES(1,?)',(json.dumps(metadata,sort_keys=True),))
        require(connection.execute('PRAGMA integrity_check').fetchone()[0] == 'ok', 'index_integrity_failed')
        connection.close()
        connection = None
        with temporary.open('rb') as synced:
            os.fsync(synced.fileno())
        temporary.chmod(0o644)
        os.link(temporary,destination)
        return {'status':'index_built_not_activated', 'path':str(destination),
            'index_sha256':digest(destination), **metadata}
    finally:
        if connection is not None:
            connection.close()
        temporary.unlink(missing_ok=True)


class Catalog:
    """Construct once for an operator-selected, hash-pinned immutable release."""
    def __init__(self, path, expected_sha256, *, game_version, language):
        self.path = Path(path)
        require(self.path.is_file() and not self.path.is_symlink(), 'regular_index_required')
        require(self.path.stat().st_size <= MAX_INPUT*2, 'index_too_large')
        require(digest(self.path) == expected_sha256, 'index_hash_mismatch')
        self.signature = self._signature()
        self.metadata = decode(self._query('SELECT document FROM meta WHERE id=1')[0][0])
        require(self.metadata.get('schema') == 'questlog.ffxiv-world-release.v1'
            and self.metadata['game_version'] == game_version and self.metadata['language'] == language, 'incompatible_world_release')

    def _signature(self):
        info = self.path.stat()
        return info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns,info.st_ctime_ns

    def _check(self):
        try:
            require(not self.path.is_symlink() and self._signature() == self.signature, 'immutable_index_changed')
        except OSError:
            raise WorldError('immutable_index_unavailable') from None

    def close(self):
        pass  # Each query closes its own thread-local connection immediately.

    def _query(self, sql, args=()):
        self._check()
        with closing(sqlite3.connect('file:'+quote(str(self.path.resolve()),safe='/')+'?mode=ro&immutable=1',uri=True)) as connection:
            connection.execute('PRAGMA query_only=ON')
            connection.execute('PRAGMA trusted_schema=OFF')
            deadline=__import__('time').monotonic()+1
            connection.set_progress_handler(lambda: int(__import__('time').monotonic()>deadline),1000)
            return connection.execute(sql,args).fetchall()

    def record(self, kind, row_id):
        self._check()
        require(kind in KINDS and type(row_id) is int and 0 < row_id <= 4294967295, 'invalid_reference_identity')
        rows = self._query('SELECT document FROM records WHERE kind=? AND row_id=?',(kind,row_id))
        row = rows[0] if rows else None
        return {'schema':'questlog.ffxiv-world-record.v1', 'release':self.metadata['release'],
            'game_version':self.metadata['game_version'], 'language':self.metadata['language'],
            'availability':'available' if row else 'missing', 'kind':kind,
            'record':decode(row[0]) if row else None, 'evidence_kind':'static_reference',
            'spoiler_boundary':'metadata_only_no_personal_story_frontier', 'personal_progress':None,
            'observed_live':False}

    def search(self, kind, query='', *, limit=20, offset=0):
        self._check()
        require(kind in KINDS and isinstance(query,str) and len(query) <= 80, 'invalid_search')
        require(type(limit) is int and 1 <= limit <= 100 and type(offset) is int and 0 <= offset <= 1000000, 'invalid_page')
        escaped = query.casefold().replace('\\','\\\\').replace('%','\\%').replace('_','\\_')
        args = (kind,'%'+escaped+'%')
        count = self._query("SELECT count(*) FROM records WHERE kind=? AND search_text LIKE ? ESCAPE '\\'",args)[0][0]
        rows = self._query("SELECT row_id,label FROM records WHERE kind=? AND search_text LIKE ? ESCAPE '\\' ORDER BY label,row_id LIMIT ? OFFSET ?",
            (*args,limit,offset))
        return {'release':self.metadata['release'], 'kind':kind, 'count':count, 'limit':limit, 'offset':offset,
            'results':[{'row_id':row[0],'name':row[1] or None} for row in rows], 'evidence_kind':'static_reference'}

    def resolve_quest_work(self, work_id):
        self._check()
        require(type(work_id) is int and 0 < work_id <= 65535, 'invalid_work_id')
        return {'status':'unverified_mapping', 'quest_row_id':None,
                'reason':'verified_release_specific_work_id_relation_not_supplied'}

    def resolve_target(self, kind, base_id):
        self._check()
        require(kind in ('event_npc','battle_npc','gathering_point') and type(base_id) is int
            and 0 < base_id <= 4294967295, 'invalid_target')
        return {'status':'unverified_mapping', 'record':None,
                'reason':'verified_kind_to_sheet_relation_not_supplied'}
