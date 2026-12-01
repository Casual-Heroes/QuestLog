"""Merge explicit reviewed rows into the NPC context builder's input manifest."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

from scripts.scan_ffxiv_npc_dialogue import REVIEW_QUEUE

AMBIENT_QUEUE = 'alfador.ffxiv-npc-ambient-review.v1'


def merge(existing, context_bytes, quest_queue, ambient_queue, approvals):
    current = json.loads(context_bytes)
    for queue, schema in ((quest_queue, REVIEW_QUEUE), (ambient_queue, AMBIENT_QUEUE)):
        if (queue['schema'] != schema or queue['context_sha256'] != sha256(context_bytes).hexdigest()
                or any(queue[key] != current[key] for key in (
                    'dialogue_source_revision', 'game_version', 'language', 'catalog_sha256', 'mappings_sha256',
                ))):
            raise ValueError('Review queue does not match the current context index')
    if (existing['revision'], existing['game_version'], existing['language']) != (
            current['dialogue_source_revision'], current['game_version'], current['language']):
        raise ValueError('The base review manifest does not match the game build')
    if existing.get('ambient_pins', ambient_queue['ambient_pins']) != ambient_queue['ambient_pins']:
        raise ValueError('Ambient source changed since the previous review')

    quests = {(row['npc_id'], row['quest_id']): row['selector'] for row in quest_queue['rows']
              if row['status'] == 'needs_review'}
    ambient = {(row['npc_id'], row['selector']['ambient_key']): row['selector']
               for row in ambient_queue['rows'] if row['status'] == 'needs_review'}
    selected_npcs = {row['npc_id'] for row in existing.get('ambient_lines', [])}
    selected_npcs.update(int(npc) for npc, row in current['npcs'].items() if row.get('opening_source'))
    lines = list(existing['lines'])
    ambient_lines = list(existing.get('ambient_lines', []))
    for approval in approvals:
        npc = approval['npc_id']
        if type(npc) is not int or npc in selected_npcs:
            raise ValueError('Select exactly one reviewed line for each new NPC')
        if set(approval) == {'npc_id', 'quest_id'}:
            if (npc, approval['quest_id']) not in quests:
                raise ValueError('Approved quest is outside the review queue')
            lines.append(quests[npc, approval['quest_id']])
        elif set(approval) == {'npc_id', 'ambient_key'}:
            if (npc, approval['ambient_key']) not in ambient:
                raise ValueError('Approved ambient dialogue is outside the review queue')
            ambient_lines.append(ambient[npc, approval['ambient_key']])
        else:
            raise ValueError('Use one quest ID or one ambient text key per NPC')
        selected_npcs.add(npc)
    return {**existing, 'lines': lines, 'ambient_pins': ambient_queue['ambient_pins'], 'ambient_lines': ambient_lines}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('base_manifest', 'context_index', 'quest_queue', 'ambient_queue', 'approved_npcs', 'output'):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    document = merge(json.loads(args.base_manifest.read_bytes()), args.context_index.read_bytes(),
                     json.loads(args.quest_queue.read_bytes()), json.loads(args.ambient_queue.read_bytes()),
                     json.loads(args.approved_npcs.read_bytes()))
    with args.output.open('x', encoding='utf-8') as destination:
        json.dump(document, destination, ensure_ascii=False, indent=2)
        destination.write('\n')
    print(f"Verified {len(document['lines'])} quest and {len(document['ambient_lines'])} ambient selectors")


if __name__ == '__main__':
    main()
