"""Local Master's Bestiary reference. Registration evidence stays in Journey."""
import json
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlencode

from django.templatetags.static import static
from django.urls import reverse

CATEGORY = 'beastmaster_bestiary'
TITLE = "Master's Bestiary"


@lru_cache(maxsize=1)
def records() -> dict[int, dict]:
    source = Path(__file__).with_name('data') / 'bestiary.json'
    return {row['id']: row for row in json.loads(source.read_text(encoding='utf-8'))['rows']}


def links(row: dict) -> dict[str, str]:
    return {
        'url': reverse('ffxiv_collection_entry', args=(CATEGORY, row['id'])),
        'icon': static(f"ffxiv/bestiary/{row['icon']}.webp"),
    }


def cards(query: str = '') -> list[dict]:
    results = []
    for row in records().values():
        search = ' '.join([row['name'], row['location'], *(a['name'] for a in row['abilities'])])
        if query.casefold() in search.casefold():
            results.append({**row, **links(row), 'search': search.lower()})
    return results


def detail(row: dict) -> dict:
    result = {**row, **links(row)}
    if row['linked']:
        filters = {'zone': row['location']} if row['kind'] == 'Zone' else {'duty_id': row['location_id']}
        result['quests'] = reverse('ffxiv_quests') + '?' + urlencode(filters)
    for direction, offset in [('previous', -1), ('next', 1)]:
        neighbor = records().get(row['id'] + offset)
        if neighbor:
            result[direction] = {**links(neighbor), 'name': neighbor['name']}
    return result
