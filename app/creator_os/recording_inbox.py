"""Owner-scoped presentation of recording markers; no invented commentary."""

import json
import re
from datetime import datetime, timezone
from urllib.parse import urlencode

from sqlalchemy import bindparam, inspect, text

from .recording import COLORS, SEGMENTS, timecode_frames
from .recording_context_store import CONTEXT_SCHEMA, table_available

REFERENCE = re.compile(r'recording:([A-Za-z0-9_-]{8,32}):([A-Za-z0-9_-]{8,80})\Z')


def clock_label(ms):
    seconds = max(0, int(ms)) // 1000
    return f'{seconds // 3600:02}:{seconds // 60 % 60:02}:{seconds % 60:02}'


def _fallback_context(item):
    note = item.get('note') or ''
    header = re.fullmatch(r'\[([a-z_]+)\] ([^\n]*)(?:\n([\s\S]*))?', note)
    if header and header[1] in (set(COLORS) | set(SEGMENTS)):
        category = header[1]
        label = SEGMENTS.get(category, category.replace('_', ' ').title())
        item['marker_type_label'] = label
        item['inbox_title'] = header[2] or label
        item['saved_note'] = header[3] or ''
        item['missing_note'] = f'{label} marker — no note captured.'
    else:
        item['saved_note'] = note
        item['missing_note'] = 'No note captured.'
    offset = item.get('stream_offset_ms')
    item['saved_elapsed'] = clock_label(offset) if type(offset) is int and offset >= 0 else None
    occurred = item.get('occurred_at_ms')
    item['captured_at'] = (datetime.fromtimestamp(occurred / 1000, timezone.utc).strftime('%Y-%m-%d %H:%M UTC')
                           if type(occurred) is int and 0 < occurred < 253402300799000 else None)
    item['project_title'] = (item['inbox_title'] + (f" at {item['saved_elapsed']}" if item['saved_elapsed'] else ''))[:200]


def recording_context(state, entry):
    category = entry.get('category', 'other')
    label = SEGMENTS.get(category, category.replace('_', ' ').title())
    at = int(entry['timestamp_ms'])
    fps = state['fps']
    frames = timecode_frames(state['resolve_start'], fps) + at * fps // 1000
    seconds, frame = divmod(frames, fps)
    resolve = f'{seconds // 3600:02}:{seconds // 60 % 60:02}:{seconds % 60:02}:{frame:02}'
    active = (state.get('active_segment') or {}).get('id') == entry['id']
    end = entry.get('end_ms')
    name = str(entry.get('name') or '').strip()
    generic = {category.casefold(), label.casefold(), 'boss fight', 'boss', 'clip', 'note'}
    title = name if name.casefold() not in generic and name else label
    session_name = state.get('name') or 'Unnamed recording session'
    return {
        'session_name': session_name, 'game': state.get('game') or 'Game not specified',
        'category_label': label, 'title': title, 'notes': entry.get('notes') or '',
        'missing_note': f'{label} marker — no note captured.',
        'elapsed': clock_label(at), 'resolve_timecode': resolve, 'fps': fps,
        'duration': 'In progress' if active else clock_label(end - at) if end is not None else 'Instant',
        'session_url': '/creatoros/recording/?' + urlencode({'session': state['id'], 'entry': entry['id']}),
        'project_title': f'{title} — {session_name} at {clock_label(at)}'[:200],
        'recording_media_id': state.get('recording_media_id'),
        'source_url': None, 'source_title': None,
    }


def enrich_recording_inbox(db, user_id, items):
    """Bounded recording/snapshot/media batches for the 100-card inbox.

    Resolve legacy recording references from saved state, so no data backfill,
    duplicate projection or per-card query is needed. Deleted/foreign state is
    never substituted with a different session.
    """
    refs = {}
    for item in items[:100]:
        item['inbox_title'] = item.get('note') or item.get('marker_type_label') or 'Marked moment'
        item['project_title'] = item['inbox_title'][:200]
        if item.get('source') == 'recording':
            _fallback_context(item)
            match = REFERENCE.fullmatch(item.get('external_event_id') or '')
            if match:
                refs.setdefault(match[1], []).append((item, match[2]))
            item['recording_context_missing'] = True
    if not refs:
        return
    query = text('SELECT public_id,state_json FROM creator_recording_sessions '
                 'WHERE user_id=:uid AND public_id IN :ids').bindparams(bindparam('ids', expanding=True))
    contexts = []
    live_rows = (db.execute(query, {'uid': user_id, 'ids': list(refs)}).mappings()
                 if inspect(db.get_bind()).has_table('creator_recording_sessions') else [])
    for row in live_rows:
        try:
            state = json.loads(row['state_json'])
            if state.get('id') != row['public_id']:
                continue
            requested = {entry_id for _, entry_id in refs[row['public_id']]}
            entries = {entry['id']: entry for entry in state['entries'] if entry['id'] in requested}
            for item, entry_id in refs[row['public_id']]:
                if entry_id not in entries:
                    continue
                context = recording_context(state, entries[entry_id])
                item.update(recording_context=context, recording_context_missing=False,
                            inbox_title=context['title'], project_title=context['project_title'])
                contexts.append(context)
        except (ValueError, TypeError, KeyError):
            # A malformed historical session cannot erase the rest of the inbox.
            continue
    unresolved = {item['marker_id']: item for item in items[:100]
                  if item.get('recording_context_missing') and type(item.get('marker_id')) is int}
    if unresolved and table_available(db):
        query = text('SELECT marker_id,session_id,entry_id,context_json FROM creator_recording_moment_contexts '
                     'WHERE user_id=:uid AND marker_id IN :ids').bindparams(bindparam('ids', expanding=True))
        for row in db.execute(query, {'uid': user_id, 'ids': list(unresolved)}).mappings():
            item = unresolved[row['marker_id']]
            match = REFERENCE.fullmatch(item.get('external_event_id') or '')
            if not match or (match[1], match[2]) != (row['session_id'], row['entry_id']):
                continue
            try:
                saved = json.loads(row['context_json'])
                if (saved.get('schema') != CONTEXT_SCHEMA or saved['session']['id'] != row['session_id']
                        or saved['entry']['id'] != row['entry_id']):
                    continue
                context = recording_context(saved['session'], saved['entry'])
                context.update(session_url=None, archived=True)
                item.update(recording_context=context, recording_context_missing=False,
                            inbox_title=context['title'], project_title=context['project_title'])
                contexts.append(context)
            except (ValueError, TypeError, KeyError):
                continue
    ids = {context['recording_media_id'] for context in contexts
           if type(context['recording_media_id']) is int and context['recording_media_id'] > 0}
    if not ids:
        return
    media_query = text("SELECT id,public_id,title FROM creator_media_assets WHERE user_id=:uid "
                       "AND id IN :ids AND state!='deleted' AND asset_type IN ('recording','vod')").bindparams(
                           bindparam('ids', expanding=True))
    media = {row['id']: row for row in db.execute(media_query, {'uid': user_id, 'ids': list(ids)}).mappings()}
    for context in contexts:
        source = media.get(context['recording_media_id'])
        if source:
            context.update(source_url='/creatoros/?' + urlencode({'view': 'workbench', 'media': source['public_id']}),
                           source_title=source['title'])
