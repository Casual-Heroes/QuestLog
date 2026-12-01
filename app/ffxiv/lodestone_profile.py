"""Public character profile details for QuestLog's existing Lodestone sync."""

import json
import logging
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from urllib.parse import urlsplit

import requests
from bs4 import BeautifulSoup
from django.core.cache import cache
from django.core.serializers.json import DjangoJSONEncoder

logger = logging.getLogger(__name__)

_PROFILE_FIELDS = {
    'Race/Clan/Gender': 'Race, clan and gender',
    'Nameday': 'Nameday',
    'Guardian': 'Guardian',
    'City-state': 'City-state',
    'Grand Company': 'Grand Company and rank',
}
_SLOT_NAMES = {
    '0': 'Main hand', '1': 'Off hand', '2': 'Head', '3': 'Body',
    '4': 'Hands', '5': 'Waist', '6': 'Legs', '7': 'Feet', '8': 'Earrings',
    '9': 'Necklace', '10': 'Bracelets', '11': 'Ring', '12': 'Ring', '13': 'Soul crystal',
}
_IMAGE_HOSTS = {'lds-img.finalfantasyxiv.com', 'img2.finalfantasyxiv.com'}
_LODESTONE_ORIGIN = 'https://na.finalfantasyxiv.com'
CASUAL_HEROES_FC_PATH = '/lodestone/freecompany/9280511457127073078/'
CASUAL_HEROES_FC_URL = _LODESTONE_ORIGIN + CASUAL_HEROES_FC_PATH
_COLLECTION_PAGE_SIZE = 12


_ATTRIBUTE_GROUPS = (
    ('core', 'Core attributes', 'fa-star', ('Strength', 'Dexterity', 'Vitality', 'Intelligence', 'Mind')),
    ('offense', 'Offense', 'fa-bolt', ('Critical Hit Rate', 'Determination', 'Direct Hit Rate')),
    ('defense', 'Defense', 'fa-shield-alt', ('Defense', 'Magic Defense')),
    ('physical', 'Physical', 'fa-bullseye', ('Attack Power', 'Skill Speed')),
    ('magic', 'Magic', 'fa-magic', ('Attack Magic Potency', 'Healing Magic Potency', 'Spell Speed')),
    ('role', 'Role', 'fa-gem', ('Tenacity', 'Piety')),
)


def group_attributes(attributes):
    """Lay out both current and older saved Lodestone attributes."""
    groups = []
    known = set()
    for key, title, icon, names in _ATTRIBUTE_GROUPS:
        known.update(names)
        rows = [row for row in attributes if row['label'] in names]
        if rows:
            groups.append({'key': key, 'title': title, 'icon': icon, 'rows': rows})
    other = [row for row in attributes if row['label'] not in known]
    if other:
        groups.append({'key': 'other', 'title': 'Other attributes', 'icon': 'fa-star', 'rows': other})
    return groups


def _image_url(image):
    src = image.get('src', '') if image else ''
    try:
        parts = urlsplit(src)
    except ValueError:
        return ''
    if parts.scheme == 'https' and parts.netloc in _IMAGE_HOSTS:
        return src
    return ''


def parse_public_profile(page, lodestone_id):
    detail = page.select_one('.character__profile')
    if detail is None:
        text = page.get_text(' ', strip=True)
        if re.search(r"character(?:['’]s)? profile is (?:set to )?private", text, re.IGNORECASE):
            return {'private': True}
        return None

    fields = []
    for label in detail.select('.character__profile__data__detail .character-block__title'):
        name = _PROFILE_FIELDS.get(label.get_text(strip=True))
        sibling = label.find_next_sibling('p')
        if name and sibling and 'character-block__title' not in sibling.get('class', ()):
            value = sibling.get_text(' ', strip=True)
            if value:
                field = {'label': name, 'value': value}
                block = label.find_parent(class_='character-block')
                icon = _image_url(block.find('img') if block else None)
                if icon and name != 'Nameday':
                    field['icon_url'] = icon
                fields.append(field)

    attributes = []
    for row in detail.select('.character__param__list tr'):
        name, value = row.select_one('th'), row.select_one('td')
        if name and value:
            attributes.append({'label': name.get_text(' ', strip=True), 'value': value.get_text(' ', strip=True)})

    resources = []
    for label in detail.select('.character__param .character__param__text'):
        name = label.get_text(strip=True)
        value = label.find_next_sibling('span')
        if name in {'HP', 'MP'} and value and value.get_text(strip=True).isdigit():
            resources.append({'label': name, 'value': int(value.get_text(strip=True))})

    gear = []
    prefix = f'/lodestone/character/{lodestone_id}/equipment/tooltip/'
    for entry in detail.select('.js__db_tooltip[data-lazy_load_url]'):
        path = entry['data-lazy_load_url']
        if not path.startswith(prefix):
            continue
        slot = path.removeprefix(prefix)
        icon = _image_url(entry.select_one('.character__item_icon__img'))
        if slot in _SLOT_NAMES and icon:
            gear.append({'slot': _SLOT_NAMES[slot], 'icon_url': icon, 'tooltip_path': path})

    job_level = detail.select_one('.character__class__data > p')
    level = re.fullmatch(r'LEVEL\s+(\d+)', job_level.get_text(strip=True)) if job_level else None
    company = page.select_one('.character__freecompany__name a[href]')
    company_path = company.get('href', '') if company else ''
    return {
        'details': fields,
        'attributes': attributes,
        'resources': resources,
        'gear': gear,
        'job_icon': _image_url(detail.select_one('.character__class_icon img')),
        'job_level': int(level[1]) if level else None,
        'free_company_url': _LODESTONE_ORIGIN + company_path
        if re.fullmatch(r'/lodestone/freecompany/[0-9]{1,20}/', company_path) else '',
        'fetched_at': datetime.now(timezone.utc),
    }


def _public_page(path, headers):
    try:
        response = requests.get(
            _LODESTONE_ORIGIN + path, headers=headers, timeout=4, allow_redirects=False,
        )
    except requests.RequestException:
        return None
    if response.status_code == 200:
        return BeautifulSoup(response.text, 'html.parser')
    return None


def _free_company_details(page, world):
    headings = {node.get_text(' ', strip=True): node for node in page.select('h3.heading--lead')}

    def section(label):
        heading = headings.get(label)
        return heading.find_next_sibling() if heading else None

    details = {}
    for label, field in (('Company Slogan', 'slogan'), ('Rank', 'rank'),
                         ('Active Members', 'members'), ('Recruitment', 'recruitment'),
                         ('Active', 'active'), ('Company Board', 'board')):
        value = section(label)
        if value and value.name == 'p':
            details[field] = value.get_text(' ', strip=True)

    tag = page.select_one('p.freecompany__text__tag')
    if tag:
        details['tag'] = tag.get_text(strip=True)
    affiliation = world.parent.find_previous_sibling(class_='entry__freecompany__gc')
    if affiliation:
        details['affiliation'] = affiliation.get_text(' ', strip=True)
    crest = [_image_url(img) for img in page.select('.entry__freecompany__crest img')[:4]]
    if crest and all(crest):
        details['crest'] = crest

    formed = section('Formed')
    date_script = formed.find('script') if formed else None
    epoch = re.search(r"\bldst_strftime\((\d{1,10}),\s*'YMD'\)", date_script.get_text()) if date_script else None
    if epoch:
        details['formed'] = datetime.fromtimestamp(int(epoch[1]), timezone.utc).date()

    reputation = []
    for row in page.select('.freecompany__reputation'):
        name = row.select_one('.freecompany__reputation__gcname')
        rank = row.select_one('.freecompany__reputation__rank')
        if name and rank:
            reputation.append({'name': name.get_text(' ', strip=True), 'rank': rank.get_text(' ', strip=True),
                               'icon': _image_url(row.find('img'))})
    if reputation:
        details['reputation'] = reputation

    ranking = section('Ranking')
    if ranking and ranking.name == 'table':
        for period in ('Weekly', 'Monthly'):
            match = re.search(rf'{period} Rank:\s*([0-9][0-9,]*|--)', ranking.get_text(' ', strip=True))
            if match:
                details[f'{period.lower()}_rank'] = match[1] if match[1] != '--' else 'No rank reported'

    estate = section('Estate Profile')
    if estate and any(cls.startswith('freecompany__estate') for cls in estate.get('class', ())):
        details['estate'] = estate.get_text(' ', strip=True)

    for label in ('Focus', 'Seeking'):
        group = section(label)
        if group and 'freecompany__focus_icon' in group.get('class', ()):
            details[label.lower()] = [
                {'name': item.p.get_text(' ', strip=True), 'icon': _image_url(item.find('img'))}
                for item in group.select('li:not(.freecompany__focus_icon--off)') if item.p
            ]
    return details


def casual_heroes_company(headers):
    """Read the public Lodestone summary for QuestLog's featured Free Company."""
    key = 'ffxiv:lodestone:casual-heroes-company:v2'
    try:
        saved = cache.get(key)
    except OSError:
        saved = None
    if saved is not None:
        return saved

    company = {}
    page = _public_page(CASUAL_HEROES_FC_PATH, headers)
    if page:
        name = page.select_one('.entry__freecompany__name')
        world = page.select_one('.entry__freecompany__gc [data-tooltip="Home World"]')
        if name and world:
            company = {'name': name.get_text(' ', strip=True), 'world': world.parent.get_text(' ', strip=True)}
            company.update(_free_company_details(page, world))
    try:
        cache.set(key, company, timeout=600 if company else 60)
    except OSError:
        logger.warning('Lodestone Free Company summary could not be cached')
    return company


def _collection_name(kind, tooltip_path, headers):
    key = f'ffxiv:collection-name:v1:{kind}:{tooltip_path.rsplit("/", 1)[1]}'
    name = cache.get(key)
    if name:
        return name
    tooltip = _public_page(tooltip_path, {**headers, 'X-Requested-With': 'XMLHttpRequest'})
    label = tooltip.select_one(f'h4.{kind}__header__label') if tooltip else None
    name = label.get_text(' ', strip=True) if label else ''
    if name:
        cache.set(key, name, timeout=24 * 60 * 60)
    return name


def public_collectibles(lodestone_id, kind, number, headers):
    """Read the current public listing before resolving one page of labels."""
    if kind not in {'mount', 'minion'}:
        return None
    path = f'/lodestone/character/{lodestone_id}/{kind}/'
    page = _public_page(path, headers)
    if not page or not page.select_one(f'.js__{kind}_list'):
        return None
    rows = []
    for entry in page.select(f'li.{kind}__list_icon'):
        tooltip_path = entry.get('data-tooltip_href', '')
        if re.fullmatch(re.escape(path) + r'tooltip/[a-f0-9]{40}', tooltip_path):
            rows.append((tooltip_path, _image_url(entry.select_one('.character__item_icon__img'))))
    pages = max(1, (len(rows) + _COLLECTION_PAGE_SIZE - 1) // _COLLECTION_PAGE_SIZE)
    number = min(number, pages)
    offset = (number - 1) * _COLLECTION_PAGE_SIZE
    visible = rows[offset:offset + _COLLECTION_PAGE_SIZE]

    def read_entry(row):
        tooltip_path, icon = row
        return {'name': _collection_name(kind, tooltip_path, headers), 'icon_url': icon}

    with ThreadPoolExecutor(max_workers=4) as workers:
        items = list(workers.map(read_entry, visible))
    return {'items': items, 'page': number, 'has_next': number < pages, 'count': len(rows)}


def public_achievements(lodestone_id, number, headers):
    path = f'/lodestone/character/{lodestone_id}/achievement/'
    page = _public_page(f'{path}?page={number}', headers)
    points = page.select_one('.achievement__point') if page else None
    if points is None:
        return None
    items = []
    for entry in page.select('a.entry__achievement'):
        href = entry.get('href', '')
        label = entry.select_one('.entry__activity__txt')
        if label and re.fullmatch(re.escape(path) + r'detail/[0-9]+/', href):
            items.append({
                'name': label.get_text(' ', strip=True),
                'icon_url': _image_url(entry.select_one('img')),
                'url': _LODESTONE_ORIGIN + href,
            })
    next_url = _LODESTONE_ORIGIN + f'{path}?page={number + 1}#anchor_achievement'
    return {
        'items': items, 'page': number,
        'has_next': any(link['href'] == next_url for link in page.select('a[href]')),
        'points': points.get_text(' ', strip=True),
    }


def read_equipped_item(item, headers):
    path = item.pop('tooltip_path')
    try:
        response = requests.get(
            f'https://na.finalfantasyxiv.com{path}',
            headers={**headers, 'X-Requested-With': 'XMLHttpRequest'},
            timeout=2,
            allow_redirects=False,
        )
    except requests.RequestException:
        return False
    if response.status_code != 200:
        return False
    tooltip = BeautifulSoup(response.text, 'html.parser')
    name = tooltip.select_one('.db-tooltip__item__name')
    if not name:
        return False
    for marker in name.select('.icon'):
        marker.decompose()
    item['name'] = name.get_text(' ', strip=True)
    link = tooltip.select_one('.db-tooltip__bt_item_detail a[href]')
    if link:
        match = re.fullmatch(r'(/lodestone/playguide/db/item/[0-9a-f]{11}/)(?:\?hq=1)?', link['href'])
        if match:
            item['database_url'] = 'https://na.finalfantasyxiv.com' + match[1]
    icon = _image_url(tooltip.select_one('.db-tooltip__item__icon__item_image'))
    if icon:
        item['icon_url'] = icon
    level = tooltip.select_one('.db-tooltip__item__level')
    if level:
        match = re.fullmatch(r'Item Level\s+(\d+)', level.get_text(' ', strip=True))
        if match:
            item['item_level'] = int(match[1])
    return True


def add_equipped_item_details(profile, headers):
    """Resolve only the public equipped slots found on the verified character page."""
    if not profile or not profile.get('gear'):
        return

    def read_item(item):
        return read_equipped_item(item, headers)

    with ThreadPoolExecutor(max_workers=5) as workers:
        results = list(workers.map(read_item, profile['gear']))
    profile['gear_partial'] = not all(results)


def resolve_legacy_gear_url(lodestone_id, item, headers):
    """Verify the equipped record by name and level before using its detail URL."""
    if not re.fullmatch(r'[0-9]{1,20}', lodestone_id) or not item.get('name'):
        return None
    matches = set()
    for number, slot in _SLOT_NAMES.items():
        if slot != item['slot']:
            continue
        current = {'tooltip_path': f'/lodestone/character/{lodestone_id}/equipment/tooltip/{number}'}
        if not read_equipped_item(current, headers):
            continue
        if (current.get('name') == item['name'] and
                (item.get('item_level') is None or current.get('item_level') == item['item_level']) and
                current.get('database_url')):
            matches.add(current['database_url'])
    return next(iter(matches)) if len(matches) == 1 else None


def _snapshot_key(character):
    return f'ffxiv:public-profile:v1:{character.user_id}:{character.id}:{character.lodestone_id}'


def read_snapshot(character):
    saved = getattr(character, 'lodestone_profile_json', None)
    if saved:
        try:
            profile = json.loads(saved)
            if profile.get('fetched_at'):
                profile['fetched_at'] = datetime.fromisoformat(profile['fetched_at'])
            return profile
        except (AttributeError, TypeError, ValueError):
            logger.warning('Saved Lodestone profile could not be decoded')
    try:
        return cache.get(_snapshot_key(character)) or {}
    except OSError:
        logger.warning('Lodestone profile cache could not be read')
        return {}


def store_snapshot(character, profile):
    """Persist the owner-bound snapshot with the existing character transaction."""
    last = read_snapshot(character) if not profile or not profile.get('gear') else {}
    if profile is None:
        if not last:
            return
        profile = last if last.get('private') else {**last, 'stale': True}
    elif not profile.get('private') and not profile.get('gear') and last.get('gear'):
        # Equipped characters have a main hand. A response with no gear is incomplete.
        profile = {**profile, 'gear': last['gear'], 'gear_stale': True}
    character.lodestone_profile_json = json.dumps(profile, cls=DjangoJSONEncoder)
