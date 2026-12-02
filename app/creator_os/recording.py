"""Owner-bound recording clock, markers and segments shared by every adapter.

Elapsed milliseconds are authoritative. Browser render ticks never change the
clock. Callers supply a transaction; row locks serialize browser/voice/deck
commands and the command ledger makes retries safe for the life of a session.
"""
from __future__ import annotations

import copy
import csv
import hashlib
import io
import json
import re
import secrets
import time
import unicodedata

from sqlalchemy import BigInteger, Column, Integer, MetaData, String, Table, Text, UniqueConstraint, delete, select, update, func
from sqlalchemy.dialects.mysql import MEDIUMTEXT
from sqlalchemy.exc import IntegrityError

SCHEMA = "creatoros.recording.v1"
FPS = (24, 25, 30, 50, 60)
COLORS = {"boss": "Red", "death": "Purple", "item": "Yellow", "story": "Blue",
          "funny": "Pink", "clip": "Green", "discovery": "Cyan",
          "commentary": "Orange", "other": "White"}
SEGMENTS = {"boss": "Boss fight", "exploration": "Exploration", "story": "Story",
            "build_loadout": "Build / loadout", "farming": "Farming", "quest": "Quest",
            "commentary": "Commentary", "other": "Other"}
COMMANDS = frozenset({"mark", "boss_toggle", "segment_start", "segment_stop", "metadata", "pause",
                     "resume", "end", "arm", "disarm", "edit", "delete", "duplicate", "undo"})
CAPTURE_COMMANDS = frozenset({"mark", "boss_toggle", "segment_start", "segment_stop"})
ACTION_FIELDS = {
    'mark': {'category', 'name', 'notes'},
    'boss_toggle': {'name', 'notes'},
    'segment_start': {'category', 'name', 'notes'},
    'segment_stop': {'category'},
    'metadata': {'name', 'notes', 'game', 'fps', 'resolve_start', 'capture_mode', 'capture_minutes', 'meld_sync', 'recording_media_id'},
    'arm': {'capture_mode', 'capture_minutes'},
    'pause': set(), 'resume': set(), 'end': set(), 'disarm': set(), 'undo': set(),
    'edit': {'entry_id', 'name', 'notes', 'timestamp_ms', 'end_ms'},
    'delete': {'entry_id'}, 'duplicate': {'entry_id'}, 'meld_state': {'recording'},
}
MAX_ENTRIES = 1000
MAX_STATE_BYTES = 512 * 1024
MAX_CAPTURE_MS = 24 * 3600000
MAX_ELAPSED_MS = 7 * 86400000
ID = re.compile(r"^[A-Za-z0-9_-]{8,80}$")
metadata = MetaData()
sessions = Table("creator_recording_sessions", metadata,
    Column("public_id", String(32), primary_key=True), Column("user_id", Integer, nullable=False, index=True),
    Column("active_owner", Integer, unique=True, nullable=True),
    Column("revision", Integer, nullable=False),
    Column("summary_json", Text, nullable=False),
    Column("state_json", Text().with_variant(MEDIUMTEXT(), 'mysql').with_variant(MEDIUMTEXT(), 'mariadb'), nullable=False),
    Column("created_at_ms", BigInteger, nullable=False), Column("updated_at_ms", BigInteger, nullable=False))
commands = Table("creator_recording_commands", metadata,
    Column("session_id", String(32), primary_key=True), Column("request_id", String(80), primary_key=True),
    Column("user_id", Integer, nullable=False),
    Column("fingerprint", String(64), nullable=False), Column("revision", Integer, nullable=False),
    Column("source", String(80), nullable=False),
    Column("created_at_ms", BigInteger, nullable=False, index=True),
    UniqueConstraint('user_id', 'request_id', name='uq_recording_owner_request'))
audits = Table("creator_recording_audit", metadata,
    Column("id", String(32), primary_key=True),
    Column("user_id", Integer, nullable=False, index=True),
    Column("session_id", String(32), nullable=False),
    Column("action", String(32), nullable=False),
    Column("source", String(80), nullable=False),
    Column("revision", Integer, nullable=False),
    Column("created_at_ms", BigInteger, nullable=False, index=True))
outbox = Table("creator_recording_outbox", metadata,
    Column("id", String(32), primary_key=True),
    Column("user_id", Integer, nullable=False),
    Column("session_id", String(32), nullable=False),
    Column("revision", Integer, nullable=False),
    Column("payload_json", Text().with_variant(MEDIUMTEXT(), 'mysql').with_variant(MEDIUMTEXT(), 'mariadb'), nullable=False),
    Column("created_at_ms", BigInteger, nullable=False, index=True),
    UniqueConstraint('session_id', 'revision', name='uq_recording_outbox_revision'))
limits = Table("creator_recording_limits", metadata,
    Column("user_id", Integer, primary_key=True),
    Column("bucket", String(16), primary_key=True),
    Column("window", BigInteger, nullable=False),
    Column("count", Integer, nullable=False))
moment_contexts = Table('creator_recording_moment_contexts', metadata,
    Column('marker_id', BigInteger, primary_key=True),
    Column('user_id', Integer, nullable=False, index=True),
    Column('session_id', String(32), nullable=False, index=True),
    Column('entry_id', String(80), nullable=False),
    Column('recording_revision', Integer, nullable=False),
    Column('context_json', Text, nullable=False),
    Column('updated_at_ms', BigInteger, nullable=False))
for _table in metadata.tables.values():
    _table.dialect_options['mysql'].update(engine='InnoDB', charset='utf8mb4', collate='utf8mb4_bin')


class RecordingError(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.public_message = message
        self.status = status


def _number(value, label, minimum=0, maximum=MAX_ELAPSED_MS):
    if type(value) is not int or not minimum <= value <= maximum:
        raise RecordingError(f"Invalid {label}.")
    return value


def _text(value, label, limit):
    if not isinstance(value, str) or len(value) > limit or "\x00" in value:
        raise RecordingError(f"Invalid {label}.")
    return value.strip()


def timecode_frames(value, fps):
    if type(fps) is not int or fps not in FPS or not isinstance(value, str):
        raise RecordingError("Unsupported frame rate or timecode.")
    match = re.fullmatch(r"(\d{2}):(\d{2}):(\d{2}):(\d{2})", value)
    if not match:
        raise RecordingError("Use HH:MM:SS:FF timecode.")
    h, m, s, f = map(int, match.groups())
    if h >= 24 or m >= 60 or s >= 60 or f >= fps:
        raise RecordingError("Timecode contains an out-of-range component.")
    return ((h * 60 + m) * 60 + s) * fps + f


def frames_timecode(frames, fps):
    _number(frames, "frame position", maximum=100 * 3600 * 60)
    seconds, f = divmod(frames, fps)
    minutes, s = divmod(seconds, 60)
    h, m = divmod(minutes, 60)
    if h >= 24:
        raise RecordingError("Resolve EDL timecode exceeds its 24-hour range.")
    return f"{h:02}:{m:02}:{s:02}:{f:02}"


def resolve_timecode(elapsed_ms, fps, start):
    return frames_timecode(timecode_frames(start, fps) + _number(elapsed_ms, "elapsed time") * fps // 1000, fps)


def elapsed(state, now_ms):
    value = state["elapsed_ms"]
    if state["status"] == "recording":
        value += max(0, now_ms - state["running_since_ms"])
    return min(MAX_ELAPSED_MS, value)


def _capture_settings(payload, state=None):
    state = state or {}
    mode = payload.get('capture_mode', state.get('capture_mode', 'timed' if state else 'until_end'))
    if mode not in ('timed', 'until_end'):
        raise RecordingError('Choose timed capture or until recording ends.')
    minutes = _number(payload.get('capture_minutes', state.get('capture_minutes', 360)),
                      'capture minutes', minimum=1, maximum=1440)
    return {'capture_mode': mode, 'capture_minutes': minutes}


def _grant_valid(state, deadline, now_ms):
    return type(deadline) is int and deadline > now_ms


def _arm(state, now_ms):
    duration = MAX_CAPTURE_MS if state['capture_mode'] == 'until_end' else min(MAX_CAPTURE_MS, state['capture_minutes'] * 60000)
    deadline = now_ms + duration
    state.update(armed_until_ms=deadline, capture_grant_until_ms=deadline, arm_on_meld_start=True)


def new_state(payload, now_ms, public_id=None):
    if not isinstance(payload, dict) or set(payload) - {"name", "game", "notes", "fps", "resolve_start", "arm_controls", "meld_sync", "capture_mode", "capture_minutes"}:
        raise RecordingError("Unsupported recording settings.")
    fps = payload.get("fps", 60)
    start = payload.get("resolve_start", "01:00:00:00")
    timecode_frames(start, fps)
    armed = payload.get("arm_controls", False)
    if type(armed) is not bool:
        raise RecordingError("arm_controls must be a boolean.")
    sync = payload.get("meld_sync", False)
    if type(sync) is not bool:
        raise RecordingError("meld_sync must be a boolean.")
    capture = _capture_settings(payload)
    duration = MAX_CAPTURE_MS if capture['capture_mode'] == 'until_end' else min(MAX_CAPTURE_MS, capture['capture_minutes'] * 60000)
    deadline = now_ms + duration if armed else 0
    return {"schema": SCHEMA, "id": public_id or secrets.token_urlsafe(18),
            "name": _text(payload.get("name", "Recording session"), "session name", 200) or "Recording session",
            "game": _text(payload.get("game", ""), "game", 64),
            "notes": _text(payload.get("notes", ""), "notes", 4000), "fps": fps, "resolve_start": start,
            "status": "paused" if sync else "recording", "created_at_ms": now_ms, "elapsed_ms": 0,
            "running_since_ms": None if sync else now_ms,
            "meld_sync": sync, "arm_on_meld_start": armed, "manual_pause": False,
            **capture, "capture_grant_until_ms": deadline,
            "armed_until_ms": deadline,
            "entries": [], "active_segment": None, "undo": []}


def public_state(state, revision, now_ms):
    result = {key: copy.deepcopy(value) for key, value in state.items() if key != "undo"}
    result.setdefault('capture_mode', 'timed')
    result.setdefault('capture_minutes', 360)
    result.update(revision=revision, server_now_ms=now_ms, current_elapsed_ms=elapsed(state, now_ms),
                  controls_armed=_grant_valid(state, state["armed_until_ms"], now_ms) and state["status"] == "recording")
    return result


def apply_command(state, payload, now_ms, *, external=False):
    if not isinstance(payload, dict) or set(payload) - {"action", "category", "name", "notes", "entry_id", "timestamp_ms", "end_ms", "expected_revision", "recording", "fps", "resolve_start", "game", "capture_mode", "capture_minutes", "meld_sync", "recording_media_id"}:
        raise RecordingError("Unsupported recording command fields.")
    if external and ('capture_mode' in payload or 'capture_minutes' in payload):
        raise RecordingError('Capture clients cannot change their authorization window.', 403)
    action = payload.get("action")
    if not isinstance(action, str):
        raise RecordingError("Choose a recording action.")
    if action in ACTION_FIELDS and set(payload) - {'action', 'expected_revision'} - ACTION_FIELDS[action]:
        raise RecordingError('Unsupported fields for this recording action.')
    if action == "meld_state":
        if not external or not state.get("meld_sync") or state["status"] == "ended" or type(payload.get("recording")) is not bool:
            raise RecordingError("Meld sync is not enabled for this recording.", 403)
        if payload["recording"] and state["status"] == "paused":
            if state.get('manual_pause'):
                raise RecordingError('Resume this manually paused recording in QuestLog first.', 409)
            state.update(status="recording", running_since_ms=now_ms,
                armed_until_ms=state.get('capture_grant_until_ms', 0) if state.get("arm_on_meld_start") else 0)
        elif not payload["recording"] and state["status"] == "recording":
            state.update(elapsed_ms=elapsed(state, now_ms), running_since_ms=None, status="paused", armed_until_ms=0)
        return
    if action not in COMMANDS or (external and action not in CAPTURE_COMMANDS):
        raise RecordingError("Recording action is not available.", 403)
    if external and not (_grant_valid(state, state["armed_until_ms"], now_ms) and state["status"] == "recording"):
        raise RecordingError("Stream controls are not armed for this recording.", 409)
    if action == 'metadata':
        if 'recording_media_id' in payload:
            media_id = payload['recording_media_id']
            if media_id is not None and (type(media_id) is not int or not 1 <= media_id <= 2**63 - 1):
                raise RecordingError('Choose a valid recording source.')
            state['recording_media_id'] = media_id
        if 'meld_sync' in payload:
            if type(payload['meld_sync']) is not bool:
                raise RecordingError('meld_sync must be a boolean.')
            state['meld_sync'] = payload['meld_sync']
        capture = _capture_settings(payload, state)
        if capture != {key: state.get(key, default) for key, default in (('capture_mode', 'timed'), ('capture_minutes', 360))}:
            state.update(armed_until_ms=0, capture_grant_until_ms=0, arm_on_meld_start=False)
        state.update(capture)
        for key, limit in (('name', 200), ('notes', 4000), ('game', 64)):
            if key in payload:
                state[key] = _text(payload[key], key, limit)
        fps, start = payload.get('fps', state['fps']), payload.get('resolve_start', state['resolve_start'])
        timecode_frames(start, fps)
        state.update(fps=fps, resolve_start=start)
        return
    position = elapsed(state, now_ms)
    if action in CAPTURE_COMMANDS and state["status"] != "recording":
        raise RecordingError("Resume the recording before adding moments.", 409)
    if action in {"pause", "resume", "end", "arm", "disarm"}:
        if state["status"] == "ended":
            raise RecordingError("This recording has ended.", 409)
        if action == "pause":
            state.update(elapsed_ms=position, running_since_ms=None, status="paused", armed_until_ms=0,
                         capture_grant_until_ms=0, arm_on_meld_start=False, manual_pause=True)
        elif action == "resume":
            if state["status"] != "paused":
                raise RecordingError("Recording is not paused.", 409)
            state.update(running_since_ms=now_ms, status="recording", manual_pause=False)
        elif action == "end":
            if state["active_segment"]:
                _stop_segment(state, position, ending=True)
            state.update(elapsed_ms=position, running_since_ms=None, status="ended", armed_until_ms=0,
                         capture_grant_until_ms=0, arm_on_meld_start=False, undo=[])
        elif action == "arm":
            if state["status"] != "recording":
                raise RecordingError("Resume before arming stream controls.", 409)
            state.update(_capture_settings(payload, {**state, 'capture_mode': state.get('capture_mode', 'timed')}))
            _arm(state, now_ms)
        else:
            state["armed_until_ms"] = 0
            state['capture_grant_until_ms'] = 0
            state['arm_on_meld_start'] = False
        return
    if action == "undo":
        if not state["undo"]:
            raise RecordingError("There is nothing to undo.", 409)
        snapshot = state["undo"].pop()
        state.update(snapshot)
        return
    snapshot = copy.deepcopy({"entries": state["entries"], "active_segment": state["active_segment"]})
    if action == "mark":
        _entry_room(state)
        category = payload.get("category", "other")
        if not isinstance(category, str) or category not in COLORS:
            raise RecordingError("Choose a valid marker category.")
        state["entries"].append({"id": secrets.token_urlsafe(12), "kind": "marker", "category": category,
            "name": _text(payload.get("name", category.title()), "name", 200),
            "notes": _text(payload.get("notes", ""), "notes", 2000), "timestamp_ms": position, "end_ms": None,
            'occurred_at_ms': now_ms})
    elif action in {"segment_start", "boss_toggle", "segment_stop"}:
        if action == "segment_stop" or (action == "boss_toggle" and state["active_segment"] and state["active_segment"]["category"] == "boss"):
            if payload.get('category') and state['active_segment'] and payload['category'] != state['active_segment']['category']:
                raise RecordingError('The active segment is a different category.', 409)
            _stop_segment(state, position)
        else:
            if state["active_segment"]:
                raise RecordingError("Stop the current segment before starting another.", 409)
            category = "boss" if action == "boss_toggle" else payload.get("category")
            if not isinstance(category, str) or category not in SEGMENTS:
                raise RecordingError("Choose a valid segment category.")
            _entry_room(state)
            state["active_segment"] = {"id": secrets.token_urlsafe(12), "kind": "segment", "category": category,
                "name": _text(payload.get("name", SEGMENTS[category]), "name", 200),
                "notes": _text(payload.get("notes", ""), "notes", 2000), "timestamp_ms": position, "end_ms": None,
                'occurred_at_ms': now_ms}
    else:
        entry = next((row for row in state["entries"] if row["id"] == payload.get("entry_id")), None)
        if entry is None:
            raise RecordingError("Recording entry was not found.", 404)
        if action == "delete":
            state["entries"].remove(entry)
        elif action == "duplicate":
            _entry_room(state)
            row = copy.deepcopy(entry)
            row["id"] = secrets.token_urlsafe(12)
            state["entries"].append(row)
        elif action == "edit":
            for key, limit in (("name", 200), ("notes", 2000)):
                if key in payload:
                    entry[key] = _text(payload[key], key, limit)
            if "timestamp_ms" in payload:
                entry["timestamp_ms"] = _number(payload["timestamp_ms"], "marker position", maximum=position)
            if "end_ms" in payload:
                if entry["kind"] != "segment":
                    raise RecordingError("Only segments have an end time.")
                entry["end_ms"] = _number(payload["end_ms"], "segment end", entry["timestamp_ms"], position)
            if entry["end_ms"] is not None and entry["end_ms"] < entry["timestamp_ms"]:
                raise RecordingError("A segment cannot end before it starts.")
    if len(state["entries"]) > MAX_ENTRIES:
        raise RecordingError("Recording entry limit reached.", 409)
    state["undo"] = (state["undo"] + [snapshot])[-3:]


def _entry_room(state):
    if len(state["entries"]) + bool(state["active_segment"]) >= MAX_ENTRIES:
        raise RecordingError("Recording entry limit reached. Export or start a new session.", 409)


def _stop_segment(state, position, *, ending=False):
    if not state["active_segment"]:
        raise RecordingError("No segment is active.", 409)
    if not ending and len(state["entries"]) >= MAX_ENTRIES:
        raise RecordingError("Recording entry limit reached.", 409)
    row = state["active_segment"]
    row["end_ms"] = max(row["timestamp_ms"], position)
    state["entries"].append(row)
    state["active_segment"] = None


def create_recording(db, user_id, payload, *, now_ms=None):
    now_ms = int(time.time() * 1000) if now_ms is None else now_ms
    if db.execute(select(sessions.c.public_id).where(sessions.c.active_owner == user_id)).first():
        raise RecordingError("End the current recording before starting another.", 409)
    state = new_state(payload, now_ms)
    db.execute(sessions.insert().values(public_id=state["id"], user_id=user_id, active_owner=user_id,
        revision=1, state_json=json.dumps(state), summary_json=_summary_json(state), created_at_ms=now_ms, updated_at_ms=now_ms))
    _audit(db, user_id, state['id'], 'create', 'browser', 1, now_ms)
    return public_state(state, 1, now_ms)


def owned_recording(db, user_id, session_id, *, lock=False):
    if not isinstance(session_id, str) or not ID.fullmatch(session_id):
        raise RecordingError("Recording was not found.", 404)
    query = select(sessions).where(sessions.c.user_id == user_id, sessions.c.public_id == session_id)
    row = db.execute(query.with_for_update() if lock else query).mappings().first()
    if not row:
        raise RecordingError("Recording was not found.", 404)
    return row


def list_recordings(db, user_id, offset=0):
    rows = db.execute(select(sessions.c.public_id, sessions.c.summary_json, sessions.c.active_owner)
        .where(sessions.c.user_id == user_id)
        .order_by(sessions.c.created_at_ms.desc(), sessions.c.public_id).limit(25).offset(offset)).mappings()
    return [{"id": row["public_id"], "name": json.loads(row["summary_json"])["name"],
             "game": json.loads(row["summary_json"])["game"], "active": row["active_owner"] is not None} for row in rows]


def active_recording(db, user_id):
    row = db.execute(select(sessions.c.summary_json, sessions.c.revision).where(
        sessions.c.active_owner == user_id, sessions.c.user_id == user_id)).mappings().first()
    return public_state(json.loads(row["summary_json"]), row["revision"], int(time.time() * 1000)) if row else None


def recording_summary(db, user_id, session_id):
    row = db.execute(select(sessions.c.summary_json, sessions.c.revision).where(
        sessions.c.user_id == user_id, sessions.c.public_id == session_id)).mappings().first()
    if not row:
        raise RecordingError("Recording was not found.", 404)
    result = public_state(json.loads(row['summary_json']), row['revision'], int(time.time() * 1000))
    result['pending_inbox_events'] = db.execute(select(func.count()).select_from(outbox).where(
        outbox.c.user_id == user_id, outbox.c.session_id == session_id)).scalar()
    return result


def _summary_json(state):
    result = {k: v for k, v in state.items() if k not in {'entries', 'undo', 'notes'}}
    result['entry_count'] = len(state['entries'])
    return json.dumps(result)


def _audit(db, user_id, session_id, action, source, revision, now_ms):
    db.execute(audits.insert().values(id=secrets.token_urlsafe(18), user_id=user_id,
        session_id=session_id, action=action, source=source, revision=revision, created_at_ms=now_ms))


def enforce_rate_limit(db, user_id, *, write=False, emergency=False, now_ms=None):
    now_ms = int(time.time() * 1000) if now_ms is None else now_ms
    bucket = 'emergency' if emergency else 'write' if write else 'read'
    maximum = 60 if emergency else 120 if write else 240
    query = select(limits).where(limits.c.user_id == user_id, limits.c.bucket == bucket)
    if not db.execute(query).first():
        try:
            with db.begin_nested():
                db.execute(limits.insert().values(user_id=user_id, bucket=bucket, window=0, count=0))
        except IntegrityError:
            pass
    row = db.execute(query.with_for_update()).mappings().one()
    window = now_ms // 60000
    count = row['count'] + 1 if row['window'] == window else 1
    if count > maximum:
        return False
    db.execute(update(limits).where(limits.c.user_id == user_id, limits.c.bucket == bucket)
        .values(window=window, count=count))
    return True


def manage_recording(db, user_id, session_id, payload):
    if not isinstance(payload, dict) or set(payload) != {'operation', 'expected_revision', 'confirmation'} or payload['confirmation'] != session_id:
        raise RecordingError('An explicit recording confirmation is required.')
    row = owned_recording(db, user_id, session_id, lock=True)
    state = json.loads(row['state_json'])
    if state['status'] != 'ended' or type(payload['expected_revision']) is not int or payload['expected_revision'] != row['revision']:
        raise RecordingError('Only a current, finished recording can be managed.', 409)
    if payload['operation'] == 'duplicate':
        state.update(id=secrets.token_urlsafe(18), name=(state['name'] + ' (copy)')[:200], undo=[])
        now = int(time.time() * 1000)
        db.execute(sessions.insert().values(public_id=state['id'], user_id=user_id, active_owner=None,
            revision=1, state_json=json.dumps(state), summary_json=_summary_json(state), created_at_ms=now, updated_at_ms=now))
        _audit(db, user_id, state['id'], 'duplicate', 'browser', 1, now)
        return public_state(state, 1, now)
    if payload['operation'] != 'delete':
        raise RecordingError('Unsupported recording operation.')
    from .recording_context_store import preserve_session_moments
    preserve_session_moments(db, user_id, state, row['revision'])
    # Preserve the minimal command tombstones so an old request cannot be
    # rebound to a different recording after the user deletes this session.
    db.execute(delete(sessions).where(sessions.c.public_id == session_id, sessions.c.user_id == user_id))
    _audit(db, user_id, session_id, 'delete', 'browser', row['revision'], int(time.time() * 1000))
    return None


def execute_command(db, user_id, session_id, payload, request_id, *, source="browser", external=False, now_ms=None):
    if not isinstance(request_id, str) or not ID.fullmatch(request_id):
        raise RecordingError("A valid idempotency key is required.")
    now_ms = int(time.time() * 1000) if now_ms is None else now_ms
    row = owned_recording(db, user_id, session_id, lock=True)
    state = json.loads(row["state_json"])
    fingerprint = hashlib.sha256(json.dumps({"payload": payload, "source": source}, sort_keys=True).encode()).hexdigest()
    previous = db.execute(select(commands).where(commands.c.user_id == user_id,
        commands.c.request_id == request_id)).mappings().first()
    if previous:
        if previous['session_id'] != session_id or previous["fingerprint"] != fingerprint:
            raise RecordingError("Idempotency key was already used for another command.", 409)
        result = public_state(state, row["revision"], now_ms)
        result["replayed"] = True
        return result
    if not isinstance(payload, dict):
        raise RecordingError("Send a command object.")
    emergency = not external and payload.get('action') in ('end', 'disarm', 'pause')
    expected = payload.get('expected_revision')
    if type(expected) is not int or expected < 1 or (expected != row['revision'] and not (emergency and expected < row['revision'])):
        raise RecordingError("Recording changed in another window. Refresh and retry.", 409)
    before = copy.deepcopy(state['entries'])
    apply_command(state, payload, now_ms, external=external)
    revision = row["revision"] + 1
    serialized = json.dumps(state)
    if len(serialized.encode('utf-8')) > MAX_STATE_BYTES:
        state['undo'] = []
        serialized = json.dumps(state)
        if len(serialized.encode('utf-8')) > MAX_STATE_BYTES and payload['action'] not in {'end', 'disarm', 'pause'}:
            raise RecordingError('Recording storage limit reached. Export this session before starting another.', 409)
    db.execute(update(sessions).where(sessions.c.public_id == session_id, sessions.c.user_id == user_id)
        .values(state_json=serialized, summary_json=_summary_json(state), revision=revision, updated_at_ms=now_ms,
                active_owner=user_id if state["status"] != "ended" else None))
    db.execute(commands.insert().values(session_id=session_id, request_id=request_id, user_id=user_id,
        fingerprint=fingerprint, revision=revision, source=source, created_at_ms=now_ms))
    _audit(db, user_id, session_id, payload['action'], source, revision, now_ms)
    if state['entries'] != before:
        from .recording_context_store import session_context
        old = {e['id']: e for e in before}
        new = {e['id']: e for e in state['entries']}
        changed = [key for key in old.keys() | new.keys() if old.get(key) != new.get(key)]
        db.execute(outbox.insert().values(id=secrets.token_urlsafe(18), user_id=user_id,
            session_id=session_id, revision=revision, created_at_ms=now_ms,
            payload_json=json.dumps({'id': session_id, 'context': session_context(state),
                'before': [old[k] for k in changed if k in old],
                'after': [new[k] for k in changed if k in new]})))
    return public_state(state, revision, now_ms)


def deliver_outbox(db, sync, *, limit=25):
    """Retry ordered inbox projections; failure never deletes its durable event.

    The caller owns the transaction. A failed session does not block unrelated
    sessions, and later revisions cannot overtake its failed projection.
    """
    older = outbox.alias('older')
    delivered = 0
    failed = []
    for _ in range(limit):
        query = select(outbox).where(~select(older.c.id).where(
            older.c.session_id == outbox.c.session_id, older.c.revision < outbox.c.revision).exists())
        if failed:
            query = query.where(outbox.c.session_id.not_in(failed))
        row = db.execute(query.order_by(outbox.c.created_at_ms, outbox.c.session_id)
            .limit(1).with_for_update(skip_locked=True)).mappings().first()
        if not row:
            break
        try:
            with db.begin_nested():
                payload = json.loads(row['payload_json'])
                sync(db, row['user_id'], {'entries': payload['before']},
                     {'id': row['session_id'], 'entries': payload['after'],
                      'context': payload.get('context'), 'revision': row['revision']})
                db.execute(delete(outbox).where(outbox.c.id == row['id']))
            delivered += 1
        except Exception as exc:
            failed.append(row['session_id'])
            # Do not log exception text/SQL, notes, tokens or the state document.
            import logging
            logging.getLogger(__name__).warning('Recording inbox projection pending', extra={
                'recording_owner_id': row['user_id'], 'recording_revision': row['revision'],
                'recording_failure_type': type(exc).__name__})
    return delivered


def prune_history(db, *, now_ms=None, batch=1000):
    """Bounded 180-day security retention; never delete recordings or outbox."""
    now_ms = int(time.time() * 1000) if now_ms is None else now_ms
    cutoff = now_ms - 180 * 86400000
    audit_ids = db.execute(select(audits.c.id).where(audits.c.created_at_ms < cutoff)
        .order_by(audits.c.created_at_ms).limit(batch)).scalars().all()
    if audit_ids:
        db.execute(delete(audits).where(audits.c.id.in_(audit_ids)))
    # Do not expire receipts for active recordings, even when they are old.
    active = select(sessions.c.public_id).where(sessions.c.public_id == commands.c.session_id,
        sessions.c.active_owner.is_not(None)).exists()
    receipts = db.execute(select(commands.c.user_id, commands.c.request_id).where(
        commands.c.created_at_ms < cutoff, ~active).limit(batch)).all()
    for owner, request_id in receipts:
        db.execute(delete(commands).where(commands.c.user_id == owner, commands.c.request_id == request_id))
    return {'audit_events_removed': len(audit_ids), 'receipts_removed': len(receipts)}


def recording_export_filename(name, format):
    """Preserve the session label while producing a portable download name."""
    if format not in ('json', 'csv', 'txt', 'edl'):
        raise RecordingError('Choose json, csv, txt, or edl.')
    stem = unicodedata.normalize('NFC', str(name or ''))
    stem = ''.join(c for c in stem if not unicodedata.category(c).startswith('C'))
    stem = re.sub(r'[<>:"/\\|?*]', '_', stem)
    stem = ' '.join(stem.split()).strip(' .')
    stem = stem.encode('utf-8')[:180].decode('utf-8', errors='ignore').rstrip(' .') or 'Recording session'
    reserved = {'CON', 'PRN', 'AUX', 'NUL', *(f'COM{i}' for i in range(1, 10)), *(f'LPT{i}' for i in range(1, 10))}
    if stem.split('.')[0].upper() in reserved:
        stem = '_' + stem
    return f'{stem}.{format}'


def export_recording(state, format):
    if state["active_segment"] and format == "edl":
        raise RecordingError("Stop the active segment before exporting EDL.")
    if format == "json":
        return json.dumps({k: v for k, v in state.items() if k != "undo"}, ensure_ascii=False, indent=2)
    rows = sorted(state["entries"], key=lambda row: row["timestamp_ms"])
    fps, start = state["fps"], state["resolve_start"]
    if format == "edl":
        if not rows:
            raise RecordingError("Add a marker or completed segment before exporting.")
        lines = ["TITLE: CreatorOS recording markers", "FCM: NON-DROP FRAME", ""]
        for index, row in enumerate(rows, 1):
            first = timecode_frames(start, fps) + row["timestamp_ms"] * fps // 1000
            last = max(first + 1, timecode_frames(start, fps) + (row["end_ms"] or row["timestamp_ms"]) * fps // 1000)
            tc, end = frames_timecode(first, fps), frames_timecode(last, fps)
            clean = lambda value: re.sub(r"[\r\n|\x00-\x1f]", " ", value)
            color = COLORS.get(row["category"], "White")
            lines += [f"{index:03}  001      V     C        {tc} {end} {tc} {end}",
                      f" |C:ResolveColor{color} |M:{clean(row['name'])} |D:{last-first}",
                      f"* {clean(row['notes'])}", ""]
        return "\n".join(lines)
    if format == "txt":
        return "\n".join(f"{resolve_timecode(r['timestamp_ms'], fps, start)} - {r['category'].upper()} - {r['name']}" for r in rows)
    if format != "csv":
        raise RecordingError("Choose json, csv, txt, or edl.")
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(["Elapsed ms", "Resolve timecode", "End ms", "Resolve end timecode", "Duration ms", "Type", "Category", "Name", "Notes", "Game", "Session", "FPS", "Resolve start"])
    def safe(value):
        value = str(value)
        return "'" + value if value.lstrip().startswith(("=", "+", "-", "@")) else value
    for r in rows:
        writer.writerow([r["timestamp_ms"], resolve_timecode(r["timestamp_ms"], fps, start), r["end_ms"],
            resolve_timecode(r["end_ms"], fps, start) if r["end_ms"] is not None else "",
            r["end_ms"] - r["timestamp_ms"] if r["end_ms"] is not None else "", r["kind"], r["category"],
            safe(r["name"]), safe(r["notes"]), safe(state["game"]), safe(state["name"]), fps, start])
    return output.getvalue()
