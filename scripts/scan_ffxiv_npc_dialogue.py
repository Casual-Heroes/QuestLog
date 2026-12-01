"""Queue bounded, issuer-matched FFXIV opening lines for editorial review."""
import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import closing
import csv
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import re
import sqlite3
from urllib.error import HTTPError, URLError

from questlog_ffxiv_world import release
from scripts.build_ffxiv_npc_context import (
    dialogue_source, display_line, fetch_dialogue, opening_sentences, speaker_key,
)

DETAIL_FIELDS = ('porter', 'service_title', 'gil_vendor', 'exchange_vendor', 'quest_roles', 'opening_source')
SCANNER = 'alfador.ffxiv-npc-opening-scan.v1'
REVIEW_QUEUE = 'alfador.ffxiv-npc-opening-review.v1'


def quest_scope(catalog, known):
    names = dict(catalog.catalog._query(
        "SELECT row_id,label FROM records WHERE kind='event_npc' AND label!=''"
    ))
    mapped = {row[0] for row in catalog._query(
        "SELECT key_id FROM mappings WHERE kind='event_npc' AND key_id=row_id"
    )}
    with_context = {int(npc) for npc, entry in known.items() if any(key in entry for key in DETAIL_FIELDS)}
    scope = []
    for (document,) in catalog.catalog._query("SELECT document FROM records WHERE kind='quest' ORDER BY row_id"):
        quest = json.loads(document)
        npc = quest['issuer_row_id']
        if quest['hidden_in_scenario_guide'] or npc not in names or npc not in mapped or npc in with_context:
            continue
        scope.append({
            'quest_id': quest['row_id'],
            'npc_id': npc,
            'npc_name': names[npc],
            'quest_name': quest['title'],
            'expansion_id': quest['expansion_id'],
            'journal_category': quest['journal_category_name'],
            'resource': quest['text_resource_id'],
        })
    return scope


def opening_candidate(raw, quest):
    """Return one preview and a builder-compatible selector for this exact issuer."""
    speaker = speaker_key(quest['npc_name'])
    if not speaker:
        return None
    prefix = f'TEXT_{quest["resource"].upper()}_{speaker}_000_'
    keys = Counter()
    candidates = []
    for _, key, text in csv.reader(StringIO(raw.decode('utf-8-sig')), strict=True):
        if not key.startswith(prefix):
            continue
        line = key[len(prefix):]
        if not re.fullmatch(r'[0-9]{1,3}', line):
            continue
        keys[key] += 1
        for index, sentence in enumerate(opening_sentences(text)):
            if display_line(sentence) and sentence.endswith('.') and len(sentence.split()) >= 8:
                candidates.append((key, line, index, sentence))
    for key, line, index, sentence in candidates:
        if keys[key] == 1:
            return {
                'preview': sentence,
                'text_key': key,
                'selector': {'quest_id': quest['quest_id'], 'speaker': speaker, 'line': line,
                             'sentence': index, 'source_sha256': sha256(raw).hexdigest()},
            }
    return None


def scan_sheet(resource, quests, revision):
    try:
        raw = fetch_dialogue(revision, resource)
        results = []
        for quest in quests:
            candidate = opening_candidate(raw, quest)
            evidence = {'source_url': dialogue_source(revision, resource), 'status': 'no_usable_opening'}
            if candidate:
                evidence.update(candidate, status='needs_review')
            results.append({**quest, **evidence})
        return results
    except HTTPError as error:
        status = 'missing_source' if error.code == 404 else 'retry_required'
    except (URLError, TimeoutError):
        status = 'retry_required'
    except (ValueError, csv.Error):
        status = 'invalid_or_unsupported_source'
    return [{**quest, 'status': status} for quest in quests]


def scan(scope, revision, identity, checkpoint, workers):
    grouped = defaultdict(list)
    no_resource = []
    for quest in scope:
        if re.fullmatch(r'[A-Za-z0-9]+_[0-9]{5}', quest['resource'] or ''):
            grouped[quest['resource']].append(quest)
        else:
            no_resource.append({**quest, 'status': 'missing_resource'})
    with closing(sqlite3.connect(checkpoint)) as db:
        db.execute('CREATE TABLE IF NOT EXISTS scan (id INTEGER PRIMARY KEY CHECK (id=1), identity TEXT NOT NULL)')
        db.execute('CREATE TABLE IF NOT EXISTS sheets (resource TEXT PRIMARY KEY, results TEXT NOT NULL)')
        db.execute('INSERT OR IGNORE INTO scan VALUES (1, ?)', (identity,))
        if db.execute('SELECT identity FROM scan WHERE id=1').fetchone()[0] != identity:
            raise ValueError('Checkpoint belongs to a different catalog, context index or scan version')
        db.commit()
        cached = {resource: json.loads(rows) for resource, rows in db.execute('SELECT resource,results FROM sheets')}
        pending = {resource: quests for resource, quests in grouped.items() if resource not in cached}
        print(f'{len(scope)} quest links, {len(pending)} sheets to fetch, {len(cached)} cached', flush=True)
        with ThreadPoolExecutor(max_workers=workers) as executor:
            futures = {executor.submit(scan_sheet, resource, quests, revision): resource
                       for resource, quests in pending.items()}
            for index, future in enumerate(as_completed(futures), start=1):
                resource = futures[future]
                rows = cached[resource] = future.result()
                if all(row['status'] != 'retry_required' for row in rows):
                    db.execute('INSERT INTO sheets VALUES (?, ?)', (resource, release.canonical(rows)))
                    db.commit()
                if index % 200 == 0:
                    print(f'Scanned {index}/{len(pending)} new sheets', flush=True)
    return sorted(no_resource + [row for rows in cached.values() for row in rows],
                  key=lambda row: row['quest_id'])


def summarize(rows):
    eras = defaultdict(lambda: {'npc_ids': set(), 'npcs_with_candidates': set(), 'links': Counter()})
    npc_ids, candidates = set(), set()
    for row in rows:
        npc = row['npc_id']
        era = eras[row['expansion_id']]
        era['links'][row['status']] += 1
        era['npc_ids'].add(npc)
        npc_ids.add(npc)
        if row['status'] == 'needs_review':
            candidates.add(npc)
            era['npcs_with_candidates'].add(npc)
    return {
        'quest_links': len(rows),
        'npc_records': len(npc_ids),
        'npc_records_with_candidates': len(candidates),
        'quest_link_status': dict(Counter(row['status'] for row in rows)),
        'expansions': {era: {'npc_records': len(values['npc_ids']),
                            'npc_records_with_candidates': len(values['npcs_with_candidates']),
                            'quest_link_status': dict(values['links'])}
                       for era, values in sorted(eras.items())},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('catalog_release', type=Path)
    parser.add_argument('current_context', type=Path)
    parser.add_argument('checkpoint', type=Path)
    parser.add_argument('review_queue', type=Path)
    parser.add_argument('--workers', type=int, choices=range(1, 9), default=6)
    args = parser.parse_args()
    if args.review_queue.exists():
        parser.error('Choose a new review queue output path')
    descriptor = json.loads(args.catalog_release.read_bytes())
    context_bytes = args.current_context.read_bytes()
    context = json.loads(context_bytes)
    revision = context['dialogue_source_revision']
    pins = {
        'game_version': descriptor['game_version'], 'language': 'English',
        'catalog_sha256': descriptor['catalog']['sha256'], 'mappings_sha256': descriptor['mappings']['sha256'],
    }
    if (descriptor['language'] != 'English' or not re.fullmatch(r'[a-f0-9]{40}', revision)
            or any(context[key] != value for key, value in pins.items())):
        raise ValueError('Context index and world catalog must match the same English build')
    provenance = {**pins, 'dialogue_source_revision': revision,
                  'context_sha256': sha256(context_bytes).hexdigest()}
    identity = release.canonical({'scanner': SCANNER, **provenance})
    catalog = release._load(release.canonical(descriptor))
    rows = scan(quest_scope(catalog, context['npcs']), revision, identity, args.checkpoint, args.workers)
    summary = summarize(rows)
    with args.review_queue.open('x', encoding='utf-8') as destination:
        json.dump({'schema': REVIEW_QUEUE, **provenance, 'summary': summary, 'rows': rows},
                  destination, ensure_ascii=False, indent=2, sort_keys=True)
        destination.write('\n')
    print(json.dumps(summary, sort_keys=True))


if __name__ == '__main__':
    main()
