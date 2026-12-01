"""Read a release-pinned projection of public quest issuer locations."""
import hashlib
import unicodedata

from .index import decode, require

SCHEMA = 'questlog.ffxiv-zone-quests.v1'
OPERATION = 'zone-quests'
MAX_PAGE = 25
PROJECTION = 'quest-starts.json'


def zone_key(value):
    return ' '.join(unicodedata.normalize('NFKC', value).replace('’', "'").casefold().split())


def public_label(value):
    if not isinstance(value, str):
        return None
    value = ''.join(char for char in value if not unicodedata.category(char).startswith('C')).strip()
    return value if value and len(value) <= 180 and '<' not in value and '>' not in value else None


class QuestStarts:
    def __init__(self, path, expected):
        require(path.stat().st_size <= 4 * 1024 * 1024, 'quest_starts_too_large')
        self.path = path
        self.signature = self._signature()
        raw = path.read_bytes()
        require(self._signature() == self.signature
                and hashlib.sha256(raw).hexdigest() == expected, 'quest_starts_changed')
        self.zones = decode(raw)
        require(isinstance(self.zones, dict), 'invalid_quest_starts')
        self.names = {}
        for name in self.zones:
            require(public_label(name) == name, 'invalid_zone_name')
            self.names.setdefault(zone_key(name), []).append(name)

    def _signature(self):
        info = self.path.stat()
        return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns

    def check(self):
        require(not self.path.is_symlink() and self._signature() == self.signature, 'quest_starts_changed')

    def page(self, zone, limit, offset):
        self.check()
        require(isinstance(zone, str) and 0 < len(zone) <= 80, 'invalid_zone_name')
        require(type(limit) is int and 1 <= limit <= MAX_PAGE and type(offset) is int
                and 0 <= offset <= 1000000, 'invalid_page')
        normalized = zone_key(zone)
        matches = self.names.get(normalized)
        if matches is None:
            candidates = {normalized[:i] + normalized[i + 1] + normalized[i] + normalized[i + 2:]
                          for i in range(len(normalized) - 1)}
            matches = sorted({name for key in candidates for name in self.names.get(key, ())})
        name = matches[0] if len(matches) == 1 else None
        rows = self.zones[name] if name is not None else []
        return {'schema': SCHEMA, 'status': 'found' if name else 'ambiguous' if matches else 'unknown_zone',
                'zone': name, 'candidates': matches[:5] if len(matches) > 1 else [],
                'count': len(rows), 'offset': offset, 'limit': limit,
                'results': rows[offset:offset + limit], 'evidence_kind': 'static_reference',
                'observed_live': False, 'personal_availability': None}


def request_schema():
    from .contracts import closed
    return closed({'operation': {'const': OPERATION},
                   'zone': {'type': 'string', 'minLength': 1, 'maxLength': 80},
                   'limit': {'type': 'integer', 'minimum': 1, 'maximum': MAX_PAGE},
                   'offset': {'type': 'integer', 'minimum': 0, 'maximum': 1000000}})


def reply_schema():
    from .contracts import closed
    label = {'type': 'string', 'minLength': 1, 'maxLength': 180}
    optional_label = {**label, 'type': ['string', 'null']}
    coordinate = {'type': 'number', 'minimum': 0, 'maximum': 100}
    row = closed({'name': label, 'level': {'type': ['integer', 'null'], 'minimum': 1},
                  'issuer': optional_label,
                  'coordinates': {'oneOf': [{'type': 'null'}, closed({'x': coordinate, 'y': coordinate})]},
                  'url': {'type': 'string', 'pattern': '^https://questlog[.]casual-heroes[.]com/ffxiv/quests/[1-9][0-9]*/$'}})
    return closed({'schema': {'const': SCHEMA}, 'status': {'enum': ['found', 'ambiguous', 'unknown_zone']},
                   'zone': optional_label, 'candidates': {'type': 'array', 'maxItems': 5, 'items': label},
                   'count': {'type': 'integer', 'minimum': 0}, 'offset': {'type': 'integer', 'minimum': 0},
                   'limit': {'type': 'integer', 'minimum': 1, 'maximum': MAX_PAGE},
                   'results': {'type': 'array', 'maxItems': MAX_PAGE, 'items': row},
                   'evidence_kind': {'const': 'static_reference'}, 'observed_live': {'const': False},
                   'personal_availability': {'type': 'null'}})
