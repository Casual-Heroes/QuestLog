"""Small, release-pinned player projection; never decode the archive in a request.

The offline builder below reads only fixed release feeds. Public consumers receive
localized text and resolved relationships, not raw decoder fields or expressions.
"""
from contextlib import closing
from functools import lru_cache
import json
from pathlib import Path
import re
import sqlite3

from . import wiki_data

ENTITY_DOMAINS = {
    'quests': 'quests', 'missions': 'missions', 'npcs': 'characters',
    'knowledge': 'knowledge', 'stages': 'stages', 'skills': 'skills',
    'bosses': 'missions', 'world': 'regions', 'activities': 'quests',
}
PROJECTION_VERSION = 1
PROJECTION_PATH = Path(__file__).resolve().parents[1] / 'runtime_data/crimson-desert-r11-player-entities.json'
BASE_URL = 'https://questlog.casual-heroes.com/soulslike/database/crimson-desert/'


def localized(value):
    """Never use numeric localization keys or developer symbols as player names."""
    if not isinstance(value, dict):
        return ''
    text = value.get('en')
    if not isinstance(text, str) or not text.strip() or text.strip().isdigit():
        return ''
    text = re.sub(r'\{StaticInfo:[^{}#]+#([^{}]+)\}', r'\1', text, flags=re.I)
    text = re.sub(r'\{Key:[^{}]+\}', '[control binding]', text, flags=re.I)
    return re.sub(r'<[^>]*>', '', re.sub(r'<br\s*/?>', '\n', text, flags=re.I)).strip()[:12000]


def _texts(row, suffix):
    return list(dict.fromkeys(
        text for key, value in row.get('localized_fields', {}).items()
        if key.endswith(suffix) and (text := localized(value))
    ))[:8]


def _identity(package, key):
    return str(key) if package == 'base' else 'dlc_01-' + str(key)


def _row(category, source, name, description=''):
    identity = _identity(source.get('package', 'base'), source['key'])
    return {
        'id': identity, 'name': name[:300], 'description': description[:12000],
        'category': category, 'item_class': category, 'equip_type': category,
        'package': source.get('package', 'base'),
        'database_url': BASE_URL + category + '/' + identity + '/',
        'relationships': [], 'details': [], 'text_variants': [],
        'availability': 'authored_record_not_runtime_completion_proof',
    }


def build_projection(destination=PROJECTION_PATH):
    """Offline, atomic promotion. No credentials, SQL changes, or release mutation."""
    # Validate the source release receipt before reading its immutable index.
    wiki_data.metadata()
    rows = {key: [] for key in ENTITY_DOMAINS}
    references = []
    skills = {}
    knowledge = {}
    # Quest/character descriptions are string-table references, not necessarily
    # pre-resolved by the normalized row exporter. Resolve exact package/tag/key;
    # conflicting strings remain unknown rather than choosing one arbitrarily.
    strings = {}
    for package in ('base', 'dlc/dlc_01'):
        for table in ('quest', 'npc', 'npcname', 'region', 'knowledge'):
            filename = table + ('.dlc_01' if package != 'base' else '') + '.jsonl'
            path = wiki_data.ROOT / 'normalized/localization' / package / 'en' / filename
            if not path.is_file():
                continue
            with path.open() as stream:
                for line in stream:
                    value = json.loads(line)
                    key = (package, int(value['tag']), str(value['key']))
                    text = localized({'en': value.get('value')})
                    if key in strings and strings[key] != text:
                        strings[key] = None
                    else:
                        strings[key] = text

    def resolve_text(package, reference):
        if not isinstance(reference, dict):
            return ''
        return strings.get((package, reference.get('category'), str(reference.get('index')))) or ''
    with closing(sqlite3.connect((wiki_data.ROOT / 'runtime/evidence.sqlite3').as_uri() + '?mode=ro&immutable=1', uri=True)) as db:
        def feed(domain):
            for payload, in db.execute('SELECT payload FROM records WHERE domain=? ORDER BY position', (domain,)):
                yield json.loads(payload)

        for source in feed('knowledge'):
            fields = source.get('fields', {})
            if fields.get('_isBlocked'):
                continue
            names, descriptions = _texts(source, '_knowledgeName'), _texts(source, '_knowledgeDesc')
            if not names or '{' in names[0]:
                continue
            row = _row('knowledge', source, names[0], descriptions[0] if descriptions else '')
            row['text_variants'] = descriptions
            rows['knowledge'].append(row)
            package = source.get('package', 'base')
            knowledge[(package, int(source['key']))] = row
            for key in ('_skillInfo', '_learnApplySkillInfo'):
                if fields.get(key):
                    skills.setdefault((package, int(fields[key])), row)
        for category, domain in ENTITY_DOMAINS.items():
            if category in ('knowledge', 'bosses', 'activities', 'quests', 'skills'):
                continue
            for source in feed(domain):
                fields = source.get('fields', {})
                if fields.get('_isBlocked'):
                    continue
                package = source.get('package', 'base')
                name = localized(source.get('name'))
                description = localized(source.get('description')) or resolve_text(package, fields.get('_desc')) or resolve_text(package, fields.get('_characterDesc'))
                descriptions = _texts(source, '_knowledgeDesc')
                if category == 'skills':
                    linked = skills.get((package, int(source['key']))) or knowledge.get((package, fields.get('_learnKnowledgeInfo')))
                    if not linked:
                        continue
                    name, description = linked['name'], linked['description']
                # Editor-only labels are not promoted just because they localized.
                if not name or '{' in name or any(term in name.casefold() for term in ('automatically extracted', 'placement stage', 'test only', 'dummy')):
                    continue
                row = _row(category, source, name, description or (descriptions[0] if descriptions else ''))
                rows[category].append(row)
                if category == 'npcs':
                    linked = knowledge.get((package, fields.get('_knowledgeInfo')))
                    if linked:
                        row['description'] = linked['description']
                        row['text_variants'] = linked['text_variants']
                        references.append((row, 'knowledge', fields['_knowledgeInfo']))
                    row['details'] = ['Named character; NPC role is not inferred from its name.']
                if category == 'skills':
                    row['text_variants'] = linked.get('text_variants', [])
                    row['details'] = ['Maximum authored level: ' + str(fields['_maxLevel'])] if fields.get('_maxLevel') else []
                    row['knowledge_url'] = linked['database_url']
                # Fixed decoded relationships only; never inspect prose for IDs.
                for field, target in (('_parentQuest', 'quests'), ('_parentMissionInfo', 'missions'),
                                      ('_parentRegionInfo', 'world'), ('_knowledgeInfo', 'knowledge')):
                    if fields.get(field):
                        references.append((row, target, fields[field]))
                for field, target in (('_stageList', 'stages'), ('_missionList', 'missions'), ('_childRegionInfoList', 'world')):
                    for key in fields.get(field) or []:
                        if isinstance(key, int):
                            references.append((row, target, key))
                hierarchy = fields.get('_hierarchyDesc') or {}
                for field, target in (('_ownerMissionInfo', 'missions'), ('_parentStage', 'stages')):
                    if hierarchy.get(field):
                        references.append((row, target, hierarchy[field]))
                # Explicit Boss token in an authored mission symbol denotes an
                # encounter mission, NOT verified character defenses or rewards.
                if category == 'missions' and re.search(r'(?:^|_)Boss(?:_|$)', str(source.get('internal_name') or fields.get('_stringKey') or ''), re.I):
                    encounter = {**row, 'category': 'bosses', 'item_class': 'bosses', 'equip_type': 'bosses',
                                 'database_url': BASE_URL + 'bosses/' + row['id'] + '/',
                                 'relationships': [], 'details': ['Authored boss encounter mission; combat statistics are not supplied.'],
                                 'classification': 'authored_boss_mission'}
                    rows['bosses'].append(encounter)
                    references.append((encounter, 'missions', source['key']))
        from .quests import quest_rows
        for category in ('quests', 'activities'):
            rows[category] = list(quest_rows(category))
        from .skills import catalog as skill_catalog
        rows['skills'] = list(skill_catalog())
        lookup = {(category, row['package'], row['id']): row for category, values in rows.items() for row in values}
        reviewed = {(row['package'], row['id']): row for category in ('quests', 'activities') for row in quest_rows(category)}
        for row, target, key in references:
            identity = _identity(row['package'], key)
            other = reviewed.get((row['package'], identity)) if target == 'quests' else lookup.get((target, row['package'], identity))
            if not other:
                continue  # No guessing cross-package overrides or dead links.
            link = {key: other[key] for key in ('id', 'name', 'category', 'database_url')}
            if link not in row['relationships']:
                row['relationships'].append(link)
    result = {'projection_version': PROJECTION_VERSION, 'source_manifest_sha256': wiki_data.MANIFEST_SHA256,
              'domains': rows, 'counts': {key: len(value) for key, value in rows.items()}}
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    import tempfile
    import os
    descriptor, temporary = tempfile.mkstemp(prefix='.cd-player-', dir=destination.parent)
    try:
        with os.fdopen(descriptor, 'w') as stream:
            json.dump(result, stream, ensure_ascii=False, separators=(',', ':'))
        os.chmod(temporary, 0o644)
        os.replace(temporary, destination)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    projection.cache_clear()
    return result['counts']


@lru_cache(maxsize=1)
def projection():
    payload = json.loads(PROJECTION_PATH.read_text())
    if payload.get('projection_version') != PROJECTION_VERSION or payload.get('source_manifest_sha256') != wiki_data.MANIFEST_SHA256:
        raise ValueError('Player entity projection does not match the selected release')
    return payload


def entity_rows(category, query='', package='all', character=''):
    if category not in ENTITY_DOMAINS:
        return ()
    if category in ('quests', 'activities'):
        from .quests import quest_rows
        return quest_rows(category, query=query, package=package)
    if category == 'skills':
        from .skills import catalog
        return catalog(query=query, package=package, character=character)
    terms = str(query).casefold().split()[:12]
    return tuple(row for row in projection()['domains'][category]
                 if (package == 'all' or row['package'] == package)
                 and all(term in (row['name'] + ' ' + row['description']).casefold() for term in terms))


def entity_detail(category, identity):
    if category == 'skills':
        from .skills import skill
        return skill(identity)
    return next((row for row in entity_rows(category) if row['id'] == identity), None)
