"""Resolve ambient dialogue through exact versioned NPC event-handler links."""
from collections import defaultdict
import csv
from hashlib import sha256
from io import StringIO
import json
import re
from urllib.request import urlopen

CORPUS = 'https://raw.githubusercontent.com/ashdam/ffxiv-corpus-en'
SHEETS = 'https://raw.githubusercontent.com/xivapi/ffxiv-datamining'
KEY = re.compile(r'DefaultTalk#([0-9]+)\.([0-9]+)')


def fetch_pinned(url, expected, size):
    with urlopen(url, timeout=35) as response:
        raw = response.read(size + 1)
    if len(raw) > size or sha256(raw).hexdigest() != expected:
        raise ValueError('Ambient source size or hash mismatch')
    return raw


def load_ambient(revision, game_version, pins, npc_names, enpc_base=None):
    corpus_revision = pins['corpus_revision']
    if any(not re.fullmatch(r'[a-f0-9]{40}', pin) for pin in (revision, corpus_revision)):
        raise ValueError('Invalid ambient source revision')
    url = f'{CORPUS}/{corpus_revision}/corpus/flat/DefaultTalk.json'
    corpus = json.loads(fetch_pinned(url, pins['corpus_sha256'], 32 * 1024 * 1024))
    if (corpus['gameVersion'], corpus['sourceLanguage'], corpus['conversation'], corpus['schemaVersion']) != (
            game_version, 'en', 'DefaultTalk', 3):
        raise ValueError('Ambient corpus must match the exact English game build and schema')
    if enpc_base is None:
        enpc_base = fetch_pinned(
            f'{SHEETS}/{revision}/csv/en/ENpcBase.csv', pins['enpc_base_sha256'], 32 * 1024 * 1024,
        ).decode('utf-8-sig')
    else:
        # The caller already verified this sheet before decoding it; bind both products to the same pin.
        if pins['enpc_base_sha256'] != enpc_base[0]:
            raise ValueError('Ambient and role sources use different ENpcBase pins')
        enpc_base = enpc_base[1]

    by_handler = defaultdict(list)
    seen = set()
    for row in corpus['entries']:
        key = row['gameKey']
        match = KEY.fullmatch(key)
        if not match or key in seen:
            raise ValueError('Duplicate or invalid ambient text key')
        seen.add(key)
        if (row.get('kind') == 'ambient' and row.get('speakerKind') == 'character'
                and row.get('unresolved') is False and row.get('speaker') and row.get('en')
                and '<' not in row['en'] and '>' not in row['en']):
            by_handler[int(match[1])].append(row)

    by_npc = {}
    for row in csv.DictReader(StringIO(enpc_base)):
        npc = int(row['#'])
        if npc not in npc_names:
            continue
        handlers = {int(row[f'ENpcData[{i}]']) for i in range(32)}
        lines = [line for handler in sorted(handlers) for line in by_handler.get(handler, ())
                 if line['speaker'].casefold() == npc_names[npc].casefold()]
        if lines:
            by_npc[npc] = lines
    return url, by_npc
