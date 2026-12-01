"""Owner-bound, positive-only FFXIV collection storage and readback."""
from hashlib import sha256
import json
from pathlib import Path
import time

from sqlalchemy import BigInteger, Column, MetaData, String, Table, Text, insert, inspect, select, text, update

from app.alfador_tracker.protocol import PLAY_CONTROL_SCOPE, PLAY_PROGRESS_SCOPE, SCOPES
from . import schema, service, state

READ = SCOPES[2]
RECORDS = {'relic_possession': 24759, 'triple_triad_cards': 17}
CATALOG = '73516017681747daec6cf8680fe5425ce98811f7873869a2af419abf213288d4'
HEX = r'[a-f0-9]{64}'
metadata = MetaData()
pilot = Table('web_ffxiv_collection_pilot', metadata,
    Column('owner_id', BigInteger, primary_key=True),
    Column('journey_id', String(64), nullable=False),
    Column('game_build', String(64), nullable=False),
    Column('producer', String(64), nullable=False), **schema.OPTIONS)
records = Table('web_ffxiv_collection_pilot_records', metadata,
    Column('journey_id', String(64), primary_key=True),
    Column('category', String(32), primary_key=True),
    Column('character_commitment', String(64), nullable=False),
    Column('grant_id', String(64), nullable=False),
    Column('generation', String(32), nullable=False),
    Column('sequence', BigInteger, nullable=False),
    Column('revision', BigInteger, nullable=False),
    Column('observed_at', BigInteger, nullable=False),
    Column('evidence_id', String(64), nullable=False),
    Column('game_build', String(64), nullable=False),
    Column('producer', String(64), nullable=False),
    Column('state', String(16), nullable=False), **schema.OPTIONS)
receipts = Table('web_ffxiv_collection_pilot_receipts', metadata,
    Column('journey_id', String(64), primary_key=True),
    Column('operation_id', String(36), primary_key=True),
    Column('digest', String(64), nullable=False),
    Column('grant_id', String(64), nullable=False),
    Column('character_commitment', String(64), nullable=False),
    Column('receipt', Text, nullable=False), **schema.OPTIONS)
consents = Table('web_ffxiv_collection_ai_consents', metadata,
    Column('journey_id', String(64), primary_key=True),
    Column('ai_grant_id', String(64), primary_key=True),
    Column('tracker_grant_id', String(64), nullable=False),
    Column('character_commitment', String(64), nullable=False), **schema.OPTIONS)


def document():
    return json.loads(Path(__file__).with_name('data').joinpath('collections-pilot.openapi.json').read_text())


def tables_available(db):
    inspector = inspect(db.connection())
    return all(inspector.has_table(table.name) for table in metadata.sorted_tables)


def configured(db, owner):
    service.require(tables_available(db), 'not_found', 404)
    row = db.execute(select(pilot).where(pilot.c.owner_id == owner).with_for_update(read=True)).mappings().first()
    service.require(row is not None, 'not_found', 404)
    return row


def bound(db, owner, journey, now, *, reviewed, grant_id=None, write=False):
    service.require(reviewed['journey_id'] == journey, 'not_found', 404)
    service.policy(db, owner)
    row = service.owned(db, owner, journey, lock=write)
    service.require(row['source_id'] is not None and row['character_commitment']
                    and (grant_id is None or row['grant_id'] == grant_id)
                    and service.source_authorized(db, row, now, also_required=(PLAY_PROGRESS_SCOPE,)),
                    'not_found', 404)
    parent = db.execute(text(
        "SELECT ended_at FROM sl_collection_sessions WHERE id=:source AND user_id=:owner "
        "AND game='ffxiv' AND COALESCE(is_archived,0)!=2"
    ), {'source': row['source_id'], 'owner': owner}).first()
    service.require(parent is not None, 'not_found', 404)
    if write:
        service.require(parent[0] is None, 'journey_completed', 409)
    return row


def selector(category, record_id):
    service.require(type(category) is str and type(record_id) is int and RECORDS.get(category) == record_id,
                    'not_found', 404)


def record_key(journey, category):
    return (records.c.journey_id == journey, records.c.category == category)


def project(db, row, category, record_id, reviewed, now):
    selector(category, record_id)
    stored = db.execute(select(records).where(*record_key(row['id'], category))).mappings().first()
    result = dict(schema='questlog.ffxiv-collection-record.v1', journey_id=row['id'],
                  category=category, record_id=record_id, server_now=now,
                  collection_revision=stored['revision'] if stored else 0)
    if (stored is None or stored['character_commitment'] != row['character_commitment']
            or stored['grant_id'] != row['grant_id']):
        return dict(result, evidence_id=None, observed_at=None, game_build=None, source='unavailable',
                    state='unknown', freshness='unknown', coverage='unknown', catalog_fingerprint=None)
    value = json.loads(row['state'])
    live = (stored['generation'] == value['generation'] and value['status'] == 'tracking'
            and value['context'] is not None and now < value['lease_until']
            and 0 <= now - stored['observed_at'] < 300
            and stored['game_build'] == reviewed['game_build'] and stored['producer'] == reviewed['producer'])
    return dict(result, evidence_id=stored['evidence_id'], observed_at=stored['observed_at'],
                source='verified_native_scan', game_build=stored['game_build'],
                state=stored['state'], freshness='fresh' if live else 'stale', coverage='partial',
                catalog_fingerprint=CATALOG if category == 'triple_triad_cards' else None)


def tracker_read(db, principal, journey, category, record_id, *, now=None):
    now = int(time.time()) if now is None else now
    reviewed = configured(db, principal.owner)
    service.authorize(db, principal, READ, now)
    row = bound(db, principal.owner, journey, now, reviewed=reviewed, grant_id=principal.grant)
    return project(db, row, category, record_id, reviewed, now)


def validate(category, data):
    service.require(category in RECORDS, 'not_found', 404)
    keys = {'schema', 'operation_id', 'category', 'status', 'expected_collection_revision',
            'character_commitment', 'generation', 'sequence', 'observed_at', 'game_build', 'producer'}
    extra = ({'record_id', 'possession'} if category == 'relic_possession'
             else {'catalog_fingerprint', 'registered_card_ids'})
    service.exact(data, keys | extra)
    service.require(data['schema'] == 'questlog.ffxiv-collection-observation.v1' and data['category'] == category)
    service.uuid(data['operation_id'])
    for key in ('game_build', 'producer', 'character_commitment'):
        service.token(data[key], HEX)
    service.token(data['generation'], r'[a-f0-9]{32}')
    service.number(data['expected_collection_revision'])
    service.number(data['sequence'], 1, 2147483647)
    service.number(data['observed_at'])
    if category == 'relic_possession':
        selector(category, data['record_id'])
        service.require(data['status'] == 'positive' and data['possession'] in ('equipped', 'in_inventory'),
                        'unsupported_collection_coverage', 409)
        return data['possession']
    ids = data['registered_card_ids']
    service.require(data['status'] == 'partial' and data['catalog_fingerprint'] == CATALOG
                    and isinstance(ids, list) and len(ids) == 1 and type(ids[0]) is int and ids[0] == 17,
                    'unsupported_collection_coverage', 409)
    return 'registered'


def tracker_write(db, principal, journey, category, data, *, now=None):
    now = int(time.time()) if now is None else now
    observed_state = validate(category, data)
    reviewed = configured(db, principal.owner)
    service.authorize(db, principal, PLAY_CONTROL_SCOPE, now, setup_journey=journey, setup_collection=True)
    service.authorize(db, principal, PLAY_PROGRESS_SCOPE, now, setup_journey=journey, setup_collection=True)
    row = bound(db, principal.owner, journey, now, reviewed=reviewed, grant_id=principal.grant, write=True)
    service.require(data['character_commitment'] == row['character_commitment'], 'not_found', 404)
    digest = sha256(service.encode(data).encode()).hexdigest()
    operation = data['operation_id']
    replay = db.execute(select(receipts).where(receipts.c.journey_id == journey,
                                                 receipts.c.operation_id == operation)).mappings().first()
    if replay:
        service.require(replay['grant_id'] == principal.grant
                        and replay['character_commitment'] == row['character_commitment'], 'not_found', 404)
        service.require(replay['digest'] == digest, 'idempotency_conflict', 409)
        return json.loads(replay['receipt'])

    service.require(all(data[key] == reviewed[key] for key in ('game_build', 'producer')),
                    'unsupported_collection_coverage', 409)
    value = json.loads(row['state'])
    generation = data['generation']
    service.require(value['status'] == 'tracking' and value['context'] is not None
                    and now < value['lease_until'] and value['generation'] == generation,
                    'fresh_tracking_context_required', 409)
    began = db.execute(select(schema.generations.c.created_at).where(
        schema.generations.c.journey_id == journey, schema.generations.c.generation == generation)).scalar_one()
    observed_at = data['observed_at']
    service.require(now - state.LEASE < observed_at <= now and observed_at >= began,
                    'stale_collection_observation', 409)
    where = record_key(journey, category)
    previous = db.execute(select(records).where(*where)).mappings().first()
    revision = previous['revision'] if previous else 0
    service.require(data['expected_collection_revision'] == revision, 'collection_revision_conflict', 409)
    if previous and previous['generation'] == generation:
        service.require(data['sequence'] > previous['sequence'], 'sequence_regression', 409)
        service.require(observed_at >= previous['observed_at'], 'stale_collection_observation', 409)
    service.grant(db, principal.owner, principal.grant, PLAY_PROGRESS_SCOPE, now,
                  also_required=(PLAY_CONTROL_SCOPE,), setup_journey=journey, setup_collection=True)
    fields = dict(character_commitment=row['character_commitment'], grant_id=principal.grant,
                  sequence=data['sequence'], revision=revision + 1, observed_at=observed_at,
                  evidence_id=service.opaque(), state=observed_state, generation=generation,
                  game_build=data['game_build'], producer=data['producer'])
    if previous:
        db.execute(update(records).where(*where).values(**fields))
    else:
        db.execute(insert(records).values(journey_id=journey, category=category, **fields))
    result = dict(schema='questlog.ffxiv-collection-receipt.v1', journey_id=journey, category=category,
                  operation_id=operation, applied_collection_revision=revision + 1, recorded_at=now)
    db.execute(insert(receipts).values(journey_id=journey, operation_id=operation, digest=digest,
              grant_id=principal.grant, character_commitment=row['character_commitment'],
              receipt=service.encode(result)))
    return result
