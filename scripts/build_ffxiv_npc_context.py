"""Build offline NPC context from a pinned world catalog and reviewed game text."""
import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
import csv
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import re
from urllib.request import urlopen

from questlog_ffxiv_world import release
from scripts.ffxiv_npc_ambient import load_ambient

SOURCE = 'https://raw.githubusercontent.com/xivapi/ffxiv-datamining'
MAX_SHEET = 128 * 1024


def dialogue_source(revision, resource):
    if not re.fullmatch(r'[a-f0-9]{40}', revision) or not re.fullmatch(r'[A-Za-z0-9]+_[0-9]{5}', resource):
        raise ValueError('Invalid game text revision or resource')
    return f'{SOURCE}/{revision}/csv/en/quest/{resource[-5:-2]}/{resource}.csv'


def fetch_dialogue(revision, resource):
    with urlopen(dialogue_source(revision, resource), timeout=15) as response:
        raw = response.read(MAX_SHEET + 1)
    if len(raw) > MAX_SHEET:
        raise ValueError(f'Game text sheet is too large for {resource}')
    return raw


def speaker_key(name):
    return re.sub(r'[^A-Z0-9]', '', name.upper())


def opening_sentences(text):
    return re.split(r'(?<=[.!?])\s+', ' '.join(text.split()))


def display_line(sentence):
    return (1 <= len(sentence) <= 150 and len(sentence.split()) <= 25
            and re.fullmatch(r"[A-Za-z0-9 .,?!:;'’─—-]+", sentence) is not None
            and sentence[-1] in '.!?')


def read_role_sheets(revision, pins):
    def load(item):
        name, expected = item
        with urlopen(f'{SOURCE}/{revision}/csv/en/{name}.csv', timeout=30) as response:
            raw = response.read(48 * 1024 * 1024 + 1)
        if len(raw) > 48 * 1024 * 1024 or sha256(raw).hexdigest() != expected:
            raise ValueError(f'Game role sheet hash mismatch for {name}')
        return name, raw.decode('utf-8-sig')

    expected_names = {'ENpcBase', 'Quest', 'JournalSection', 'ChocoboTaxiStand',
                      'ChocoboTaxi', 'GilShop', 'GilShopItem', 'SpecialShop', 'TopicSelect'}
    if set(pins) != expected_names:
        raise ValueError('Incomplete game role sheet pins')
    with ThreadPoolExecutor(max_workers=4) as workers:
        return dict(workers.map(load, pins.items()))


def game_rows(sheets, name):
    return csv.DictReader(StringIO(sheets[name]))


def quest_role(quest, sections, unlocks):
    section = sections.get(quest['journal_section_id'], '')
    if section.startswith('Main Scenario'):
        return 'main_scenario'
    if quest['journal_category_name'] == 'Role Quests':
        return 'role_quest'
    if section == 'Class & Job Quests':
        return 'class_job'
    if quest['row_id'] in unlocks:
        return 'feature_unlock'
    if section.startswith('Allied Society Quests'):
        return 'allied_society'
    if section == 'Chronicles of a New Era':
        return 'raid_trial_story'
    return None


def service_facts(sheets, names, titles):
    routes = {int(row['#']): int(row['Location']) for row in game_rows(sheets, 'ChocoboTaxi')}
    stands = {int(row['#']): row for row in game_rows(sheets, 'ChocoboTaxiStand')}
    gil_shops = {int(row['#']) for row in game_rows(sheets, 'GilShop')
                 if row['Quest'] == '0' and row['FestivalId'] == '0'}
    shops_with_stock = {int(row['#'].partition('.')[0]) for row in game_rows(sheets, 'GilShopItem')
                        if row['Item'] != '0'}
    gil_shops &= shops_with_stock
    exchanges = {int(row['#']) for row in game_rows(sheets, 'SpecialShop')
                 if any(int(value or 0) > 0 for key, value in row.items()
                        if re.fullmatch(r'Item\[\d+\]\.Item\[0\]', key))}
    menus = {int(row['#']): {int(row[f'Shop[{i}]']) for i in range(10)}
             for row in game_rows(sheets, 'TopicSelect')}
    result = {}
    for row in game_rows(sheets, 'ENpcBase'):
        npc = int(row['#'])
        if npc not in names:
            continue
        handlers = {int(row[f'ENpcData[{i}]']) for i in range(32)} - {0}
        facts = {}
        taxi_stands = handlers & stands.keys()
        if len(taxi_stands) == 1:
            stand = stands[next(iter(taxi_stands))]
            destinations = []
            for i in range(8):
                route = int(stand[f'TargetLocations[{i}]'])
                destination = stands.get(routes.get(route))
                if route and destination and destination['PlaceName'] and destination['PlaceName'] not in destinations:
                    destinations.append(destination['PlaceName'])
            if stand['PlaceName'] and destinations:
                label = (titles.get(npc) or names[npc]).casefold()
                mount = {
                    'chocobokeep': 'chocobo', 'amarokeep': 'amaro', 'aged amaro tamer': 'amaro',
                    'falcon porter': 'falcon', 'blue falcon porter': 'falcon', 'alpacakeep': 'alpaca',
                }.get(label)
                facts['porter'] = {'stand': stand['PlaceName'], 'mount': mount}
        shops = handlers | {shop for handler in handlers for shop in menus.get(handler, ())}
        if shops & gil_shops:
            facts['gil_vendor'] = True
        if shops & exchanges:
            facts['exchange_vendor'] = True
        if facts:
            result[npc] = facts
    return result


def read_opening(quest, name, selector, revision):
    resource = quest['text_resource_id']
    speaker = speaker_key(name)
    if (not speaker or speaker != selector['speaker'] or not re.fullmatch(r'[0-9]{1,3}', selector['line'])
            or type(selector['sentence']) is not int or selector['sentence'] < 0):
        raise ValueError('Invalid opening dialogue selector or speaker')
    raw = fetch_dialogue(revision, resource)
    if sha256(raw).hexdigest() != selector['source_sha256']:
        raise ValueError(f'Game text hash mismatch for {resource}')
    key = f'TEXT_{resource.upper()}_{speaker}_000_{selector["line"]}'
    matches = [text for _, row_key, text in csv.reader(StringIO(raw.decode('utf-8-sig'))) if row_key == key]
    if len(matches) != 1:
        raise ValueError(f'Missing or ambiguous opening dialogue for {resource}')
    sentences = opening_sentences(matches[0])
    sentence = sentences[selector['sentence']]
    if 'excerpt_start' in selector:
        start = selector['excerpt_start']
        if not start.strip() or sentence.count(start) != 1:
            raise ValueError(f'Excerpt start moved for {resource}')
        sentence = sentence[sentence.index(start):]
        sentence = sentence[0].upper() + sentence[1:]
    if 'excerpt_end' in selector:
        excerpt, separator, _ = sentence.partition(f'{selector["excerpt_end"]},')
        if not separator:
            raise ValueError(f'Excerpt boundary moved for {resource}')
        sentence = excerpt + selector['excerpt_end'] + '.'
    if not display_line(sentence):
        raise ValueError(f'Opening dialogue outside display bounds for {resource}')
    return sentence, key


def build(release_path, selections_path):
    descriptor = json.loads(release_path.read_text())
    catalog = release._load(release.canonical(descriptor))
    selections = json.loads(selections_path.read_text())
    revision = selections['revision']
    if (not re.fullmatch(r'[a-f0-9]{40}', revision)
            or selections['game_version'] != descriptor['game_version']
            or selections['language'] != descriptor['language'] or selections['language'] != 'English'):
        raise ValueError('Dialogue source and world catalog must match the supported English game build')

    issuer_ids = {row[0] for row in catalog._query(
        "SELECT key_id FROM mappings WHERE kind='event_npc' AND key_id=row_id"
    )}
    names = dict(catalog.catalog._query("SELECT row_id,label FROM records WHERE kind='event_npc' AND label!=''"))
    names = {npc: name for npc, name in names.items() if npc in issuer_ids}
    sheets = read_role_sheets(revision, selections['role_sheets']) if 'role_sheets' in selections else {}
    sections = {int(row['#']): row['Name'] for row in game_rows(sheets, 'JournalSection')} if sheets else {}
    unlocks = {int(row['#']) for row in game_rows(sheets, 'Quest')
               if row['EventIconType'] in {'8', '10'} and row['HideOfferIcon'] == 'False'} if sheets else set()
    counts = defaultdict(lambda: {'catalog_quests': 0, 'sidequest_npcs': set(), 'reviewed_openings': 0})
    entries = {}
    roles_by_expansion = defaultdict(lambda: defaultdict(set))
    quest_sources = {}
    for (raw,) in catalog.catalog._query("SELECT document FROM records WHERE kind='quest'"):
        quest = json.loads(raw)
        expansion = counts[quest['expansion_id']]
        expansion['catalog_quests'] += 1
        issuer = quest['issuer_row_id']
        if issuer not in names or quest['hidden_in_scenario_guide']:
            continue
        entry = entries.setdefault(issuer, {'name': names[issuer], 'opening': None})
        if role := quest_role(quest, sections, unlocks):
            roles = entry.setdefault('quest_roles', [])
            if role not in roles:
                roles.append(role)
            roles_by_expansion[quest['expansion_id']][role].add(issuer)
        if quest['text_resource_id']:
            quest_sources[quest['row_id']] = quest
        if quest['repeatable'] or not (quest['journal_category_name'] or '').endswith('Sidequests'):
            continue
        expansion['sidequest_npcs'].add(issuer)

    if sheets:
        titles = dict(catalog.catalog._query(
            "SELECT row_id,json_extract(document,'$.title') FROM records WHERE kind='event_npc'"
        ))
        for npc, facts in service_facts(sheets, names, titles).items():
            entries.setdefault(npc, {'name': names[npc], 'opening': None}).update(facts)
        public_titles = {
            'Mender': 'mender', 'Mentor of Reparations': 'mender', 'Merchant & Mender': 'mender',
            'Independent Arms Mender': 'mender', 'Innkeep': 'inn', 'Ferry Skipper': 'ferry',
            'Retainer Vocate': 'retainer',
        }
        for npc, title in titles.items():
            if npc in names and title in public_titles:
                entries.setdefault(npc, {'name': names[npc], 'opening': None})['service_title'] = public_titles[title]

    for selection in selections['lines']:
        quest = quest_sources[selection['quest_id']]
        issuer = quest['issuer_row_id']
        entry = entries[issuer]
        if entry['opening'] is not None:
            raise ValueError('More than one selected introduction for an NPC')
        sentence, key = read_opening(quest, entry['name'], selection, revision)
        entry['opening'] = sentence
        entry['opening_source'] = {
            'quest_id': quest['row_id'], 'sheet': quest['text_resource_id'], 'key': key,
            'sha256': selection['source_sha256'],
        }
        counts[quest['expansion_id']]['reviewed_openings'] += 1

    ambient_selections = selections.get('ambient_lines', [])
    if ambient_selections:
        ambient_pins = selections['ambient_pins']
        ambient_ids = {row['npc_id'] for row in ambient_selections}
        verified_sheet = (selections['role_sheets']['ENpcBase'], sheets['ENpcBase']) if sheets else None
        _, ambient = load_ambient(revision, descriptor['game_version'], ambient_pins,
                                  {npc: names[npc] for npc in ambient_ids}, verified_sheet)
        for selection in ambient_selections:
            npc = selection['npc_id']
            entry = entries.setdefault(npc, {'name': names[npc], 'opening': None})
            if entry['opening'] is not None:
                raise ValueError('More than one selected introduction for an NPC')
            matches = [line for line in ambient.get(npc, ()) if line['gameKey'] == selection['ambient_key']]
            index = selection['sentence']
            if len(matches) != 1 or type(index) is not int or index < 0:
                raise ValueError('Missing or ambiguous reviewed ambient line')
            sentence = opening_sentences(matches[0]['en'])[index]
            if not display_line(sentence):
                raise ValueError('Ambient line outside display bounds')
            entry['opening'] = sentence
            entry['opening_source'] = {'key': selection['ambient_key'],
                                       'sha256': ambient_pins['corpus_sha256']}

    return {
        'schema': 'alfador.ffxiv-npc-context.v1',
        'game_version': descriptor['game_version'],
        'language': descriptor['language'],
        'catalog_sha256': descriptor['catalog']['sha256'],
        'mappings_sha256': descriptor['mappings']['sha256'],
        'dialogue_source_revision': revision,
        'role_source_sha256': selections.get('role_sheets', {}),
        'ambient_source': selections.get('ambient_pins') if ambient_selections else None,
        'reviewed_ambient_openings': len(ambient_selections),
        'named_mapped_npcs': len(names),
        'service_coverage': dict(Counter(key for entry in entries.values() for key in (
            'porter', 'gil_vendor', 'exchange_vendor', 'service_title',
        ) if key in entry)),
        'coverage': {
            expansion: {**values, 'sidequest_npcs': len(values['sidequest_npcs']),
                        'quest_roles': {role: len(issuers) for role, issuers in roles_by_expansion[expansion].items()}}
            for expansion, values in sorted(counts.items())
        },
        'npcs': entries,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('catalog_release', type=Path)
    parser.add_argument('reviewed_lines', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    document = build(args.catalog_release, args.reviewed_lines)
    with args.output.open('x', encoding='utf-8') as output:
        json.dump(document, output, sort_keys=True, ensure_ascii=False, separators=(',', ':'))
        output.write('\n')
    print(json.dumps({'unique_npcs': len(document['npcs']), 'coverage': document['coverage']}, sort_keys=True))


if __name__ == '__main__':
    main()
