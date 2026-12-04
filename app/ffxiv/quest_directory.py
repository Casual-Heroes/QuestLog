"""Browse the public QuestLog quest snapshot by the same selectors as Core."""
import csv
import json
import re
import sqlite3
from collections import defaultdict
from contextlib import closing
from functools import lru_cache
from pathlib import Path

from app.ffxiv.item_catalog import CatalogUnavailable, normalize_name
from app.ffxiv.quest_catalog import catalog_file
from questlog_ffxiv_journeys.labels import label

PAGE_SIZE = 25
CATEGORIES = {
    'main-scenario': 'Main scenario',
    'class': 'Combat class quests',
    'job': 'Combat job quests',
    'role': 'Role quests',
    'crafting': 'Crafting quests',
    'gathering': 'Gathering quests',
    'dungeon': 'Dungeons',
    'raid': 'Raids',
    'trial': 'Trials',
    'alliance-raid': 'Alliance raids',
}
DUTY_LINKS = Path(__file__).with_name('data') / 'quest_duties.tsv'
_CLASS_JOBS = (
    'GLA PGL MRD LNC ARC CNJ THM CRP BSM ARM GSM LTW WVR ALC CUL MIN BTN FSH '
    'PLD MNK WAR DRG BRD WHM BLM ACN SMN SCH ROG NIN MCH DRK AST SAM RDM BLU '
    'GNB DNC RPR SGE VPR PCT BST'
).split()
CLASS_CODES = frozenset(_CLASS_JOBS[:7] + ['ACN', 'ROG'])
CRAFT_CODES = frozenset(_CLASS_JOBS[7:15])
GATHER_CODES = frozenset(_CLASS_JOBS[15:18])
MAIN_SCENARIO = frozenset({
    'seventh umbral era', 'seventh astral era', 'heavensward', 'post-dragonsong war',
    'stormblood', 'post-ala mhigan liberation', 'shadowbringers', 'endwalker', 'dawntrail',
})
BEASTMASTER_UNLOCK = {
    'job': 'BST',
    'expansion_required': 'Dawntrail',
    'issuer': 'Excited Adventurer',
    'location': {'area': 'New Gridania', 'x': 11.8, 'y': 13.6},
    'source': 'Square Enix Beastmaster job guide',
    'source_url': 'https://na.finalfantasyxiv.com/jobguide/beastmaster/',
}


def verified_job_unlock(quest_id: int, name: str) -> dict | None:
    if quest_id == 71026 and name == 'Strangers in the Wood':
        return BEASTMASTER_UNLOCK
    return None


def key(value: str) -> str:
    return ' '.join(normalize_name(value).replace('’', "'").split())


def _signature(path: Path) -> tuple[int, int, int, int]:
    stat = path.stat()
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns


def _duties(path: Path, journal_digest: str | None) -> dict:
    with path.open(encoding='utf-8', newline='') as feed:
        if feed.readline().strip() != journal_digest:
            return {}
        result = defaultdict(list)
        for row in csv.DictReader(feed, delimiter='\t'):
            result[int(row['quest_id'])].append({
                'id': int(row['duty_id']), 'name': row['name'],
                'category': row['kind'], 'relationship': row['relationship'],
            })
        return dict(result)


@lru_cache(maxsize=1)
def _index(path: Path, signature: tuple, duty_path: Path, duty_signature: tuple):
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as db:
        source = dict(db.execute('SELECT key, value FROM metadata'))
        records = [json.loads(payload) for payload, in db.execute('SELECT payload FROM quests')]
    links = _duties(duty_path, source.get('journal_sha256'))
    jobs = {code: label('ClassJob', identity) or code for identity, code in enumerate(_CLASS_JOBS, 1)}
    quests = {}
    duties_by_id = {}
    zones = set()
    genres = set()
    for quest in records:
        quest_id = quest['id']
        genre = quest.get('genre') or ''
        category = genre.casefold()
        requirement = quest.get('class_requirement') or ''
        codes = set(re.findall(r'\b[A-Z]{3}\b', requirement)) & jobs.keys()
        codes.update(code for code, name in jobs.items() if category == f'{name.casefold()} quests')
        locations = {location['area'] for location in [quest.get('location'), *(
            location for step in quest.get('steps', []) for location in step.get('locations', [])
        )] if location and location.get('area')}
        duties = links.get(quest_id, [])
        duties_by_id.update((duty['id'], duty['name']) for duty in duties)
        cats = {entry['category'] for entry in duties}
        if codes & CLASS_CODES:
            cats.add('class')
        if codes - CLASS_CODES - CRAFT_CODES - GATHER_CODES:
            cats.add('job')
        if 'role quests' in category:
            cats.add('role')
        if codes & CRAFT_CODES or 'of the hand' in requirement.casefold() or 'land or hand' in requirement.casefold():
            cats.add('crafting')
        if codes & GATHER_CODES or 'of the land' in requirement.casefold():
            cats.add('gathering')
        if category in MAIN_SCENARIO:
            cats.add('main-scenario')
        summary = {
            'id': quest_id, 'name': quest['name'], 'level': quest.get('level'),
            'genre': genre, 'issuer': quest.get('issuer'), 'location': quest.get('location'),
            'zones': sorted(locations, key=key), 'categories': sorted(cats), 'jobs': sorted(codes),
            'duties': duties, 'step_count': len(quest.get('steps', [])),
        }
        if unlock := verified_job_unlock(quest_id, quest['name']):
            summary['verified_job_unlock'] = unlock
        searchable = key(' '.join((
            quest['name'], genre, quest.get('issuer') or '', *(jobs[code] for code in codes),
            *(duty['name'] for duty in duties),
        )))
        quests[quest_id] = (quest, summary, searchable)
        zones.update(locations)
        if genre:
            genres.add(genre)
    if _signature(path) != signature or _signature(duty_path) != duty_signature:
        raise CatalogUnavailable
    return source, quests, sorted(zones, key=key), sorted(genres, key=key), jobs, duties_by_id


def catalog():
    try:
        path = catalog_file().resolve()
        return _index(path, _signature(path), DUTY_LINKS, _signature(DUTY_LINKS))
    except (sqlite3.Error, OSError, ValueError) as error:
        raise CatalogUnavailable from error


def browse(*, q: str = '', zone: str = '', category: str = '', job: str = '',
           genre: str = '', duty_id: int | None = None, page: int = 1) -> dict:
    source, records, zones, genres, jobs, duties = catalog()
    query, zone, genre = key(q), key(zone), key(genre)
    matches = []
    for _, row, searchable in records.values():
        if (zone and not any(key(value) == zone for value in row['zones'])
                or category and category not in row['categories']
                or job and job not in row['jobs']
                or genre and genre != key(row['genre'])
                or duty_id is not None and not any(duty['id'] == duty_id for duty in row['duties'])
                or query and query != str(row['id']) and query not in searchable):
            continue
        exact = query in (str(row['id']), key(row['name']))
        exact_duty = any(
            duty['id'] == duty_id or query == key(duty['name']).removeprefix('the ')
            or query == key(duty['name']) for duty in row['duties']
        )
        unlock = row.get('verified_job_unlock', {}).get('job')
        matches.append((not exact, not exact_duty, not (unlock and (job == unlock or query == key(jobs[unlock]))),
                        key(row['name']), row['id'], row))
    matches.sort()
    total = len(matches)
    pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
    page = max(1, min(page, pages))
    offset = (page - 1) * PAGE_SIZE
    return {'source': source, 'total': total, 'page': page, 'pages': pages,
            'results': [row[-1] for row in matches[offset:offset + PAGE_SIZE]],
            'zones': zones, 'genres': genres, 'jobs': jobs, 'duties': duties, 'catalog_count': len(records)}


def record(quest_id: int) -> tuple[dict, dict | None]:
    source, quests, *_ = catalog()
    match = quests.get(quest_id)
    return source, {**match[0], **match[1]} if match else None
