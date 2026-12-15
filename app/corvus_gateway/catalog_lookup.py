"""Exact release-compiled static records, with live public-build visibility.

Only fixed, reviewed artifacts are opened. No user/build data is cached here.
Ordinary reads do not initialize the full regulation calculator/catalog graph.
"""
import hashlib
import json
import re
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / 'runtime_data/er_err_site/research-lookup-20261117-v1'
ERR_ROOT = ROOT.with_name('research-lookup-err-23113-v1')

# Filled by the offline compiler; these hashes are part of the pinned source.
RELEASES = {'err': {'index_sha256': '4f92ae9f4c6c83c2ca615ad61b7fc36794422bbe4babedae98b9fa78270a9213', 'pack_sha256': '0371bd5dd3d9fde5cde5e0b762322ab0c12790ced82a17d5d6114c879e628e34', 'pack_bytes': 176469146, 'version': '2.3.11.3'}, 'elden_ring': {'version': '1.17.3', 'index_sha256': 'e32fb45dd1654f82ac249f1dd18f17678553ea34b4874ce72886b7f4ce1ff4a0', 'pack_sha256': 'ab1b60fc53ee2be1e943b5d8b4cad40e8c09bd6038ed60c79a18c7db4de23aca', 'pack_bytes': 63159619}}


def _hashed(path):
    value = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(64 * 1024), b''):
            value.update(chunk)
    return value.hexdigest()


@lru_cache(maxsize=2)
def _index(game):
    expected = RELEASES.get(game)
    if expected is None:
        raise ValueError('Unsupported static lookup game')
    root = ERR_ROOT if game == 'err' else ROOT
    path = root / game / 'index.json'
    if path.is_symlink() or path.stat().st_size > 32 * 1024 * 1024:
        raise RuntimeError('Invalid static lookup index')
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected['index_sha256']:
        raise RuntimeError('Static lookup index checksum mismatch')
    value = json.loads(raw)
    if (value.get('schema') != 'questlog.static-lookup.v1'
            or value.get('game') != game or value.get('version') != expected['version']
            or value.get('pack_sha256') != expected['pack_sha256']
            or not isinstance(value.get('records'), list)
            or not isinstance(value.get('analysis'), dict)):
        raise RuntimeError('Invalid static lookup contract')
    pack = root / game / 'records.json'
    if (pack.is_symlink() or pack.stat().st_size != expected['pack_bytes']
            or _hashed(pack) != expected['pack_sha256']):
        raise RuntimeError('Static lookup record checksum mismatch')
    return value


def _read(game, span):
    _index(game)
    if (not isinstance(span, list) or len(span) != 2
            or any(type(n) is not int for n in span)
            or span[0] < 1 or not 0 < span[1] <= 8 * 1024 * 1024
            or sum(span) > RELEASES[game]['pack_bytes']):
        raise RuntimeError('Invalid static lookup record span')
    root = ERR_ROOT if game == 'err' else ROOT
    with (root / game / 'records.json').open('rb') as stream:
        stream.seek(span[0]); raw = stream.read(span[1])
    if len(raw) != span[1]:
        raise RuntimeError('Incomplete static lookup record')
    return json.loads(raw)


@lru_cache(maxsize=2)
def _by_key(game):
    result = {}
    for entry in _index(game)['records']:
        result.setdefault((entry['category'], entry['key']), entry)
    return result


def raw_record(game, category, key):
    if category == 'builds':
        from .public_builds import public_build_rows
        from .views import _record_key, _decode_json_fields
        return next((_decode_json_fields(row) for row in public_build_rows(game)
                     if _record_key(row) == key), None)
    entry = _by_key(game).get((category, key))
    return _read(game, entry['raw']) if entry else None


def public_record(game, category, key):
    if category == 'builds':
        from .views import _public_record
        row = raw_record(game, category, key)
        return _public_record(game, row, include_vins_detail=True) if row is not None else None
    entry = _by_key(game).get((category, key))
    return _read(game, entry['public']) if entry else None


_CATEGORY_ALIASES = {
    'build': 'builds', 'weapon': 'weapons', 'spell': 'spells',
    'talisman': 'talismans', 'armors': 'armor', 'npc': 'npcs',
    'quest': 'quests', 'location': 'locations', 'boss': 'bosses',
    'spirit': 'spirits', 'tear': 'tears', 'class': 'classes',
    'ash': 'ashes', 'affinity': 'affinities', 'fortune': 'fortunes',
    'curio': 'curios',
}

_ERR_CATEGORY_ALIASES = {
    'shields': 'weapons', 'shield': 'weapons', 'greatshields': 'weapons',
    'greatshield': 'weapons', 'great shield': 'weapons', 'great shields': 'weapons',
    'tower shield': 'weapons', 'tower shields': 'weapons', 'towershield': 'weapons',
    'items': 'goods', 'item': 'goods', 'items and goods': 'goods', 'item goods': 'goods',
    'key item': 'quest_items', 'key items': 'quest_items', 'quest item': 'quest_items',
    'quest items': 'quest_items', 'quest and key items': 'quest_items',
    'quest items and keys': 'quest_items', 'map markers': 'map', 'interactive map': 'map',
    'patch changes': 'patches', 'patch notes': 'patches', 'patch': 'patches',
    'sorcery': 'spells', 'sorceries': 'spells', 'incantation': 'spells', 'incantations': 'spells',
    'magic': 'spells', 'ashes of war': 'ashes', 'ash of war': 'ashes',
    'starting classes': 'classes', 'starting class': 'classes', 'starting equipment': 'classes',
    'spirit ashes': 'spirits', 'spirit ash': 'spirits', 'crystal tears': 'tears', 'crystal tear': 'tears',
    'dungeons': 'locations', 'dungeon': 'locations', 'locations and dungeons': 'locations',
    'difficulties': 'difficulty', 'challenges': 'difficulty', 'difficulty and challenges': 'difficulty',
}


def canonical_category(game, category):
    from .game_services import fail
    if not isinstance(category, str):fail('invalid_record_category')
    category = category.strip().casefold()
    if game == 'err':
        category = ' '.join(re.sub(r'[_-]+', ' ', category.replace('&', ' and ')).split())
        category = _ERR_CATEGORY_ALIASES.get(category, category)
    category = _CATEGORY_ALIASES.get(category, category)
    # Builds are a live public source even when no build is currently published.
    allowed = {row['category'] for row in _index(game)['records']} | {'builds'}
    if category and category not in allowed:fail('unsupported_record_category')
    return category


def page(game, query, limit, offset, category=''):
    category = canonical_category(game, category)
    from .public_builds import public_build_rows
    from .views import _record_category, _record_key, _record_name, _search_field_values, _decode_json_fields, _public_record
    candidates = [(entry, None) for entry in _index(game)['records']]
    # Publication and bans are checked on every request, even a static search,
    # exactly as in the previous combined catalog. Owner content is never indexed.
    for source in public_build_rows(game):
        row = _decode_json_fields(source)
        candidates.append(({'category': _record_category(row), 'key': _record_key(row),
                            'name': ' '.join(_record_name(row).casefold().split()),
                            'search': ' '.join(_search_field_values(row)).casefold()}, row))
    def filtered(text):
        terms = tuple(dict.fromkeys(text.casefold().split()))
        selected = [(entry, row) for entry, row in candidates
                    if (not category or entry['category'] == category)
                    and all(term in entry['search'] for term in terms)]
        if terms:
            normalized = ' '.join(text.casefold().split())
            def rank(pair):
                name = pair[0]['name']
                if name == normalized:return 0
                if name.startswith(normalized):return 1
                if all(term in name for term in terms):return 2
                return 3
            selected.sort(key=rank)
        return selected
    # Try the literal query first. Only a redundant explicit qualifier for the
    # already selected dataset is removed after it produces no matching rows.
    # This never changes games, opens a private source or retries an API call.
    selected = filtered(query)
    if not selected:
        label = {'err': r'Elden\s+Ring(?::)?\s+Reforged', 'elden_ring': r'Elden\s+Ring'}[game]
        narrowed = re.sub(r'(?:\s+(?:in|for))?\s+' + label + r'\s*$', '', query, flags=re.I).strip()
        if narrowed == query.strip():
            narrowed = re.sub(r'^' + label + r'(?:\s*:\s*|\s+)', '', query, flags=re.I).strip()
        if category == 'builds' and ' '.join(narrowed.casefold().split()) in {
                'build', 'builds', 'public', 'published', 'public builds', 'published builds',
                'all builds', 'all public', 'all published', 'all public builds', 'all published builds'}:
            narrowed = ''
        if narrowed != query.strip():selected = filtered(narrowed)
    candidates = selected
    return [_public_record(game, row) if row is not None else _read(game, entry['public'])
            for entry, row in candidates[offset:offset + limit]]


def categories(game):
    from collections import Counter
    from .public_builds import public_build_rows
    counts = Counter(row['category'] for row in _index(game)['records'])
    builds = public_build_rows(game)
    if builds:counts['builds'] += len(builds)
    return counts


def analysis_record(game, category, item_id=None, name=''):
    group = _index(game)['analysis'].get(category)
    if group is None:
        # New categories must be compiled/reviewed before this path can claim
        # evidence. Do not initialize a giant fallback or invent an empty item.
        raise ValueError('Unsupported compiled analysis category')
    span = None
    try:
        if item_id not in (None, ''):span = group['ids'].get(str(int(item_id)))
    except (TypeError, ValueError):pass
    if span is None and str(name or '').strip():span = group['names'].get(str(name).strip().casefold())
    return _read(game, span) if span is not None else None
