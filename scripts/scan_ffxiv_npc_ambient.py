"""Queue source-linked ambient NPC dialogue for review without publishing it."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

from questlog_ffxiv_world import release
from scripts.build_ffxiv_npc_context import display_line, opening_sentences
from scripts.ffxiv_npc_ambient import load_ambient
from scripts.scan_ffxiv_npc_dialogue import DETAIL_FIELDS


def candidates(by_npc, names):
    for npc, lines in sorted(by_npc.items()):
        for line in lines:
            for index, sentence in enumerate(opening_sentences(line['en'])):
                if display_line(sentence) and sentence.endswith('.') and len(sentence.split()) >= 8:
                    yield {'npc_id': npc, 'npc_name': names[npc], 'status': 'needs_review',
                           'preview': sentence, 'selector': {
                               'npc_id': npc, 'ambient_key': line['gameKey'], 'sentence': index,
                           }}
                    break
            else:
                continue
            break


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('catalog_release', type=Path)
    parser.add_argument('current_context', type=Path)
    parser.add_argument('ambient_pins', type=Path)
    parser.add_argument('review_queue', type=Path)
    args = parser.parse_args()
    if args.review_queue.exists():
        parser.error('Choose a new review queue output path')
    descriptor = json.loads(args.catalog_release.read_bytes())
    raw_context = args.current_context.read_bytes()
    existing = json.loads(raw_context)
    pins = json.loads(args.ambient_pins.read_bytes())
    provenance = {
        'game_version': descriptor['game_version'], 'language': descriptor['language'],
        'catalog_sha256': descriptor['catalog']['sha256'], 'mappings_sha256': descriptor['mappings']['sha256'],
    }
    if any(existing[key] != value for key, value in provenance.items()) or provenance['language'] != 'English':
        raise ValueError('Existing context and NPC catalog version mismatch')

    catalog = release._load(release.canonical(descriptor))
    names = dict(catalog.catalog._query("SELECT row_id,label FROM records WHERE kind='event_npc' AND label!=''"))
    mapped = {row[0] for row in catalog._query(
        "SELECT key_id FROM mappings WHERE kind='event_npc' AND key_id=row_id"
    )}
    with_context = {int(npc) for npc, record in existing['npcs'].items()
                    if any(key in record for key in DETAIL_FIELDS)}
    unresolved = {npc: name for npc, name in names.items() if npc in mapped and npc not in with_context}

    revision = existing['dialogue_source_revision']
    url, by_npc = load_ambient(revision, provenance['game_version'], pins, unresolved)
    rows = list(candidates(by_npc, unresolved))
    summary = {'eligible_npc_records': len(unresolved), 'same_speaker_linked_records': len(by_npc),
               'npc_records_with_candidates': len(rows)}
    with args.review_queue.open('x', encoding='utf-8') as destination:
        json.dump({'schema': 'alfador.ffxiv-npc-ambient-review.v1', **provenance,
                   'context_sha256': sha256(raw_context).hexdigest(), 'dialogue_source_revision': revision,
                   'ambient_pins': pins, 'source_url': url, 'summary': summary, 'rows': rows},
                  destination, ensure_ascii=False, indent=2)
        destination.write('\n')
    print(json.dumps(summary, sort_keys=True))


if __name__ == '__main__':
    main()
