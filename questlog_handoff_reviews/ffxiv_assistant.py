"""Read-only assistant projection for the first full-FFXIV quest-reader handoff."""

from sqlalchemy import or_, select

from . import execution, store

ARTIFACT = 'FFXIV-GENERAL-QUESTS-MYTHIC-20261124-BUILD01.md'
SHA256 = '8a803e278b2b5abf97bb7d015af93263c12e8eff2574943cf36b39727e80f431'
SCHEMA = 'questlog.ffxiv-assistant-handoff.v1'

STEPS = (
    ('Mythic add-on', 'Identify the ClientStructs DLL actually loaded by the game. Review the available-offer and map-marker layouts and produce a diagnostic pinned to the reviewed hash.'),
    ('Mythic Desktop', 'Verify forwarding and record actual voice playback start for the matched live quest tip.'),
    ('Server A', 'Verify the observed quest ID against QuestLog’s patch-tagged FFXIV reference and record the review outcome.'),
    ('Server B', 'Package matched Core changes against the reported candidate06 baseline. Verify the running baseline first and preserve the Mythic-only pilot binding.'),
    ('Player', 'After the matched build is approved and installed, approach one eligible Dawntrail quest. Expect one tip and no repeat while nearby.'),
)
EVIDENCE = (
    'Hash and identity of the ClientStructs DLL loaded by FFXIV and the pinned diagnostic build.',
    'The same eligible quest row ID in both offer and map marker, with locked offers excluded.',
    'Ordinary journal forwarding still works, and Desktop records one actual spoken tip with no repeat.',
)


def snapshot(db, owner):
    store.authorized(db, owner)
    rows = db.execute(select(store.reviews).where(
        store.reviews.c.sha256 == SHA256,
        or_(store.reviews.c.path == ARTIFACT, store.reviews.c.path.endswith('/' + ARTIFACT)),
        store.reviews.c.status != 'superseded',
    ).limit(2)).mappings().all()
    # Two active identities require an operator to resolve the duplicate.
    row = rows[0] if len(rows) == 1 else None
    card = {
        'schema': SCHEMA, 'game': 'ffxiv', 'scope': 'full_game',
        'acceptance_case': 'One eligible Dawntrail quest approach',
        'title': 'FFXIV generalized quest-reader review',
        'artifact': ARTIFACT, 'sha256': SHA256, 'sender': 'Windows / FFXIV integration',
        'target': 'Mythic', 'requested_action': 'Review the native quest reader and produce a pinned diagnostic.',
        'blocker': 'The scratch build compiled. The running game’s ClientStructs DLL and its offer and map-marker layouts still need native verification.',
        'steps': [{'machine': label, 'action': action} for label, action in STEPS],
        'required_evidence': list(EVIDENCE), 'review': None, 'events': [],
        'status': 'review_identity_ambiguous' if rows else 'awaiting_questlog_review',
    }
    if row is None:
        return card

    review = store.public(row)
    card['review'] = {'id': review['id'], 'revision': review['revision']}
    card['status'] = review['status']
    plan = review['plan'] or {}
    expected_plan = plan.get('action') == 'review_only' and plan.get('target') in ('addon', 'desktop')
    if review['status'] == 'ready' and not expected_plan:
        card['status'] = 'review_plan_mismatch'
    actions = db.execute(select(store.events).where(
        store.events.c.review_id == review['id'],
        store.events.c.action.in_(('acknowledge', 'approve')),
    ).order_by(store.events.c.revision.desc(), store.events.c.id).limit(100)).mappings().all()
    for event in reversed(actions):
        if event['actor_id'] is None:
            continue
        if event['action'] == 'approve' and (
            not expected_plan or event['plan_digest'] != review['plan_digest']
        ):
            continue
        card['events'].append({
            'id': event['id'],
            'type': 'acknowledged' if event['action'] == 'acknowledge' else 'approved',
            'at': event['created_at'],
        })

    if expected_plan and review['status'] == 'ready':
        card['events'].append({
            'id': f"{review['id']}:ready:{review['plan_digest']}", 'type': 'review_ready',
        })
    if expected_plan and row['status'] == 'approved':
        receipt = execution.verified_completions(db).get(review['id'])
        if receipt:
            card['status'] = 'completed'
            card['events'].append({
                'id': f"{review['id']}:completed:{receipt['receipt_sha256']}",
                'type': 'completed', 'receipt_name': receipt['receipt_name'],
                'receipt_sha256': receipt['receipt_sha256'],
            })
    return card
