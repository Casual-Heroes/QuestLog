"""Reviewed quest lines and activities, never the raw quest containers."""
from functools import lru_cache
import hashlib
import json
import re
import html
import unicodedata

from . import wiki_data

ARCHIVE_SHA256 = 'c9a75c2ec88be2c2b95a0aafaa2a7ffd6388add254cbb20ffbb5d37e203abcd2'
REVISION = 'player-quests-r2'
ROOT = wiki_data.ROOT.parent / '3479-r11-player-quests-r2'
FEEDS = {'quests': 'site/quests.jsonl', 'activities': 'site/activity-collections.jsonl'}
BASE_URL = 'https://questlog.casual-heroes.com/soulslike/database/crimson-desert/'


def meaningful_name(value):
    if not isinstance(value, str):
        return False
    text = unicodedata.normalize('NFKC', html.unescape(re.sub(r'<[^>]+>', ' ', value))).strip()
    token = text.casefold().strip('[](){}').strip()
    return any(c.isalnum() for c in text) and token not in {
        'unknown', 'tbd', 'tba', 'todo', 'placeholder', 'unnamed', 'unnamed quest', 'untranslated',
    } and not re.match(r'^(quest_|mission_|textdialog_|loc_)', token)


def player_entry(source):
    """Defense in depth for old projections; never derive titles from symbols."""
    if not meaningful_name(source.get('name')):
        return None
    objectives = [dict(obj) for obj in source['objectives'] if meaningful_name(obj.get('name'))
        and obj['name'].casefold() not in {'effort scene', 'breathing control scene', 'cutscene', 'scene', 'loading'}
        and not obj['name'].casefold().endswith(' liberation loading')]
    ids = {obj['id'] for obj in objectives}
    for obj in objectives:
        if obj['parent_objective_id'] not in ids:
            obj['parent_objective_id'] = None
        obj['next_objectives'] = [link for link in obj['next_objectives'] if link['id'] in ids]
    return {**source, 'objectives': objectives, 'objective_count': len(objectives),
        'show_objective_count': bool(objectives) and source.get('show_objective_count', True),
        'initial_objective_id': source['initial_objective_id'] if source['initial_objective_id'] in ids else None}


def public_id(identity, table='questinfo'):
    match = re.fullmatch(r'(base|dlc/dlc_01):'+table+r':(\d+)', str(identity))
    if not match:
        raise ValueError('Invalid quest identity')
    return match[2] if match[1] == 'base' else 'dlc_01-' + match[2]


def validate_rows(rows):
    seen = set()
    for row in rows:
        key = row['id']
        public_id(key)
        if key in seen or key != row['package'] + ':questinfo:' + row['source_key']:
            raise ValueError('Duplicate or cross-package quest identity')
        seen.add(key)
        objectives = row['objectives']
        if len(objectives) > 250:
            raise ValueError('Quest objective bound exceeded')
        ids = {obj['id'] for obj in objectives}
        if len(ids) != len(objectives) or row['objective_count'] != len(objectives):
            raise ValueError('Invalid objective count or duplicate identity')
        if row['initial_objective_id'] is not None and row['initial_objective_id'] not in ids:
            raise ValueError('Missing initial objective')
        parents = {}
        for objective in objectives:
            if len(objective['rewards']) > 100 or len(objective['next_objectives']) > 100:
                raise ValueError('Objective branch or reward bound exceeded')
            public_id(objective['id'], 'missioninfo')
            # Authored DLC quest versions may explicitly include base objectives.
            # Keep their exact identities; do not infer package activation.
            parent = objective['parent_objective_id']
            if parent is not None and (parent not in ids or parent == objective['id']):
                raise ValueError('Invalid parent objective')
            parents[objective['id']] = parent
            if any(link['id'] not in ids for link in objective['next_objectives']):
                raise ValueError('Unresolved objective branch')
            if any(reward['kind'] not in ('item', 'knowledge') for reward in objective['rewards']):
                raise ValueError('Unreviewed reward kind')
        for start in parents:
            ancestors = set()
            while start is not None:
                if start in ancestors:
                    raise ValueError('Cyclic parent relationship')
                ancestors.add(start); start = parents[start]
    return rows


@lru_cache(maxsize=1)
def release():
    receipt = json.loads((ROOT / 'installation.json').read_text())
    if receipt['archive_sha256'] != ARCHIVE_SHA256 or receipt['baseline_manifest_sha256'] != wiki_data.MANIFEST_SHA256:
        raise ValueError('Quest release does not match reviewed baseline')
    manifest_path = ROOT / 'manifest.json'
    if hashlib.sha256(manifest_path.read_bytes()).hexdigest() != receipt['manifest_sha256']:
        raise ValueError('Quest manifest integrity mismatch')
    manifest = json.loads(manifest_path.read_text())
    artifacts = {entry['path']: entry for entry in manifest['artifacts']}
    output = {}
    for category, name in FEEDS.items():
        path = ROOT / name
        with path.open('rb') as stream:
            digest = hashlib.file_digest(stream, 'sha256').hexdigest()
        expected = artifacts[name]
        if digest != expected['sha256'] or path.stat().st_size != expected['bytes']:
            raise ValueError('Quest feed integrity mismatch')
        with path.open() as stream:
            rows = [json.loads(line) for line in stream if line.strip()]
        if len(rows) != expected['records']:
            raise ValueError('Quest feed count mismatch')
        filtered = [entry for row in validate_rows(rows) if (entry := player_entry(row)) is not None]
        output[category] = tuple(_present(row, category) for row in validate_rows(filtered))
    return output


def _present(source, category):
    identity = public_id(source['id'])
    row = {key: source[key] for key in ('name', 'description', 'package', 'group_name', 'repeatable',
           'objective_count', 'show_objective_count', 'quest_giver', 'start_location', 'walkthrough', 'journey_target')}
    row.update({'id': identity, 'quest_identity': source['id'], 'category': category,
        'item_class': category, 'equip_type': 'Quest' if category == 'quests' else 'Activity collection',
        'database_url': BASE_URL+category+'/'+identity+'/', 'relationships': [], 'details': [],
        'text_variants': [], 'quest_revision': REVISION, 'is_quest_record': True,
        'availability': 'authored_record_not_runtime_completion_proof'})
    by_id = {obj['id']: obj for obj in source['objectives']}

    def objective_link(identity):
        other = by_id[identity]
        return {'id': identity, 'name': other['name'],
            'anchor': 'objective-'+public_id(identity, 'missioninfo')}

    row['initial_objective'] = objective_link(source['initial_objective_id']) if source['initial_objective_id'] else None
    row['objectives'] = [{
        'id': obj['id'], 'name': obj['name'], 'description': obj['description'],
        'anchor': 'objective-'+public_id(obj['id'], 'missioninfo'),
        'parent_objective': objective_link(obj['parent_objective_id']) if obj['parent_objective_id'] else None,
        'authored_root_order': obj['authored_root_order'], 'optional': obj['optional'],
        'next_objectives': [{**objective_link(link['id']), 'conditional': link['conditional'],
                             'has_authored_delay': link['has_authored_delay']} for link in obj['next_objectives']],
        'rewards': [{key: reward[key] for key in ('kind', 'target_id', 'name', 'quantity', 'chance', 'conditional')}
                    for reward in obj['rewards']],
    } for obj in source['objectives']]
    return row


def quest_rows(category, query='', package='all'):
    terms = str(query).casefold().split()[:12]
    return tuple(row for row in release()[category] if (package == 'all' or row['package'] == package)
        and all(term in ' '.join([row['name'], row['group_name'] or '', row['description'] or '',
                                 *(obj['name'] for obj in row['objectives'])]).casefold() for term in terms))


def status():
    return {'revision': REVISION, 'archive_sha256': ARCHIVE_SHA256,
            'counts': {category: len(rows) for category, rows in release().items()},
            'guaranteed_completion_rewards': False, 'player_completion_inferred': False}
