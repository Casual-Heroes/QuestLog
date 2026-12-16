"""Private Companion producer and owner preference contracts."""
import json
from functools import lru_cache
from hashlib import sha256
import time

from sqlalchemy import BigInteger, Boolean, Column, MetaData, Table, Text, func, insert, inspect, select, update

from app.alfador_tracker.enrollment_views import body
from app.alfador_tracker.protocol import SCOPES
from app.alfador_tracker.views import endpoint
from app.ffxiv import collection_catalog
from . import collections_pilot, milestones, schema, service, state

META = MetaData()
key = milestones.column
prefs = Table('web_ffxiv_companion_preferences', META, key('journey_id', 64, True),
              key('grant_id', 64), key('character_commitment', 64), Column('automatic', Boolean, nullable=False),
              **schema.OPTIONS)
pins = Table('web_ffxiv_companion_producers', META, key('journey_id', 64, True), key('domain', 32, True),
             key('game_build', 64), key('producer', 64), key('catalog_sha256', 64), **schema.OPTIONS)
positives = Table('web_ffxiv_companion_positives', META, key('journey_id', 64, True), key('domain', 32, True),
                  key('character_commitment', 64, True), key('grant_id', 64, True),
                  Column('record_id', BigInteger, primary_key=True, autoincrement=False),
                  Column('observed_at', BigInteger, nullable=False), **schema.OPTIONS)
operations = Table('web_ffxiv_companion_operations', META, key('journey_id', 64, True),
                   key('operation_id', 36, True), key('grant_id', 64), key('character_commitment', 64),
                   key('domain', 32), key('generation', 32), key('digest', 64),
                   Column('sequence', BigInteger, nullable=False), Column('observed_at', BigInteger, nullable=False),
                   Column('body', Text, nullable=False), **schema.OPTIONS)
REGISTRATION = ('orchestrion_rolls', 'triple_triad_cards')
SLOTS = ('main_hand', 'off_hand', 'head', 'body', 'hands', 'legs', 'feet', 'ears', 'neck',
         'wrists', 'right_ring', 'left_ring', 'soul_crystal')
GEAR_SCOPE = sha256(service.encode(list(SLOTS)).encode()).hexdigest()


def available(db):
    inspector = inspect(db.connection())
    return all(inspector.has_table(table.name) for table in META.sorted_tables)


def binding(row):
    return dict(grant_id=row['grant_id'], character_commitment=row['character_commitment'])


def opted_in(db, row):
    return bool(db.execute(select(prefs.c.automatic).filter_by(journey_id=row['id'], **binding(row))).scalar())


def set_preference(db, canonical, enabled, now):
    service.require(type(enabled) is bool and available(db), 'not_found', 404)
    site_row = db.execute(select(schema.journeys.c.id).where(
        schema.journeys.c.source_id == canonical['id'], schema.journeys.c.owner_id == canonical['user_id']
    )).scalar_one_or_none()
    service.require(site_row is not None, 'not_found', 404)
    row = service.owned(db, canonical['user_id'], site_row, lock=True)
    service.require(row['character_commitment'] and canonical['ended_at'] is None
                    and service.source_authorized(db, row, now, also_required=(service.PLAY_PROGRESS_SCOPE,)),
                    'not_found', 404)
    criteria = prefs.c.journey_id == row['id']
    fields = dict(**binding(row), automatic=enabled)
    if db.execute(select(prefs.c.journey_id).where(criteria)).first():
        db.execute(update(prefs).where(criteria).values(**fields))
    else:
        db.execute(insert(prefs).values(journey_id=row['id'], **fields))


@lru_cache(maxsize=1)
def cards():
    try:
        with collection_catalog.open_catalog() as db:
            names = {r[0]:r[1] for r in db.execute("SELECT id,name FROM collectibles WHERE category='cards' ORDER BY id")}
    except collection_catalog.CatalogUnavailable:
        return {}
    digest = sha256(service.encode(list(names)).encode()).hexdigest()
    return names if len(names) == 475 and digest == collections_pilot.CATALOG else {}


def approved_ids(domain):
    if domain == 'triple_triad_cards':
        return cards(), collections_pilot.CATALOG
    if domain == 'orchestrion_rolls':
        catalog, _ = milestones.contract()
        return catalog['orchestrions'].keys(), milestones.CATALOG_PIN
    return (), GEAR_SCOPE


def approved(db, row, domain):
    ids, digest = approved_ids(domain)
    if domain in REGISTRATION and not ids:
        return None
    return db.execute(select(pins).filter_by(journey_id=row['id'], domain=domain, catalog_sha256=digest)).mappings().first()


def secure_row(db, principal, journey, now, *, write=False):
    service.require(available(db), 'not_found', 404)
    return milestones.authorized(db, principal.owner, journey, now, principal=principal, write=write)


def cursor_rows(row, domain, generation):
    return select(operations).filter_by(journey_id=row['id'], domain=domain, generation=generation, **binding(row))


def project_gear(db, row, now):
    value = json.loads(row['state'])
    context = value['context'] if milestones.current(value, now) else None
    pin = approved(db, row, 'gear')
    if not context or not pin or value.get('companion_job_epoch') is None:
        return None
    stored = db.execute(cursor_rows(row, 'gear', value['generation']).order_by(
        operations.c.sequence.desc()).limit(1)).mappings().first()
    gear = json.loads(stored['body']) if stored else {}
    matches = stored and 0 <= now-stored['observed_at'] < state.LEASE and all(
        gear.get(field) == expected for field, expected in (
            ('job_id', context['job_id']), ('job_epoch', value['companion_job_epoch']),
            ('producer', pin['producer']), ('game_build', pin['game_build'])))
    return {'job_id': context['job_id'], 'level': context['level'], 'job_epoch': value['companion_job_epoch'],
            'slots': gear['slots'] if matches else None, 'observed_at': stored['observed_at'] if matches else None,
            'valid_until': min(value['lease_until'], stored['observed_at'] + state.LEASE) if matches else None}


def registration_observations(db, row, domain=None):
    # Read callers already authorize the current grant and Journey owner.
    # Durable positive registrations belong to this verified character and Journey.
    query = select(positives.c.domain, positives.c.record_id,
                   func.max(positives.c.observed_at).label('observed_at')).where(
        positives.c.journey_id == row['id'],
        positives.c.character_commitment == row['character_commitment'])
    if domain is not None:
        query = query.where(positives.c.domain == domain)
    else:
        query = query.where(positives.c.domain.in_(REGISTRATION))
    return db.execute(query.group_by(positives.c.domain, positives.c.record_id)
                      .order_by(positives.c.record_id, positives.c.domain))


def registered_rows(db, row):
    return ((domain, record_id) for domain, record_id, _ in registration_observations(db, row))


def browser_projection(db, row, now, *, owner):
    if not available(db) or not service.source_authorized(db, row, now, also_required=(service.PLAY_PROGRESS_SCOPE,)):
        return None
    catalog, _ = milestones.contract()
    registered = {domain: [] for domain in REGISTRATION}
    for domain, identity in registered_rows(db, row):
        if domain == 'triple_triad_cards':
            name = cards().get(identity)
        else:
            name = catalog['orchestrions'].get(identity, {}).get('name')
        if name:
            registered[domain].append(name)
    gear = project_gear(db, row, now)
    if gear and gear['slots']:
        from .presentation import gear_slots

        try:
            source = milestones.authorized(db, owner, row['id'], now)
        except service.TrackerError as exc:
            if exc.status in (403, 404):
                return None
            raise
        if any(source[key] != row[key] for key in (
                'owner_id', 'source_id', 'grant_id', 'character_commitment', 'revision')):
            return None
        details = gear_slots(gear['slots'], browser=True)
        gear['display_slots'] = details
        gear['character_label'] = source['character_label']
        # Older browsers still consume the name map and detail endpoint.
        gear['slots'] = {entry['slot']: entry['item']['name'] or 'Item name unavailable'
                         for entry in details if entry['item'] is not None}
    return {'automatic':opted_in(db, row), 'registered':registered,
            'gear':gear, 'gear_enabled':bool(approved(db, row, 'gear'))}


@endpoint(['GET'], scope=SCOPES[2])
def read(request, db, principal, journey_id):
    now = int(time.time())
    row = secure_row(db, principal, journey_id, now)
    value = json.loads(row['state'])
    generation = value['generation'] if milestones.current(value, now) else None
    domains = {}
    for domain in (*REGISTRATION, 'gear'):
        if pin := approved(db, row, domain):
            previous = db.execute(cursor_rows(row, domain, generation).with_only_columns(
                func.max(operations.c.sequence))).scalar_one() if generation else None
            domains[domain] = {k: pin[k] for k in ('game_build', 'producer', 'catalog_sha256')}
            domains[domain]['last_sequence'] = previous or 0
    registered = {domain: [] for domain in REGISTRATION}
    for domain, identity in registered_rows(db, row):
        registered[domain].append(identity)
    return {'schema':'questlog.ffxiv-companion-state.v1', 'journey_id':journey_id, 'generation':generation,
            'automatic':opted_in(db, row), 'domains':domains, 'registered':registered,
            'gear':project_gear(db, row, now)}


@endpoint(['POST'], scope=SCOPES[2], body_max=8192)
def automatic_relic(request, db, principal, journey_id):
    now = int(time.time())
    row = secure_row(db, principal, journey_id, now, write=True)
    service.require(opted_in(db, row), 'automatic_tracking_disabled', 409)
    frame = body(request)
    service.require(frame.get('domain') == 'relic_milestones')
    # Existing writer performs the same exact producer, request and receipt checks.
    return milestones.write(db, principal, journey_id, frame, now)


@endpoint(['POST'], scope=SCOPES[2], body_max=8192)
def write(request, db, principal, journey_id):
    now = int(time.time())
    frame = body(request)
    fields = {'schema','operation_id','generation','character_commitment','observed_at','sequence',
              'domain','game_build','producer','catalog_sha256'}
    domain = frame.get('domain')
    service.require(domain in (*REGISTRATION, 'gear'))
    service.exact(frame, fields | ({'job_id','job_epoch','slots'} if domain == 'gear' else {'positive_ids'}))
    service.require(frame['schema'] == 'questlog.ffxiv-companion-observation.v1')
    service.uuid(frame['operation_id'])
    service.number(frame['sequence'], 1, 2147483647)
    service.number(frame['observed_at'])
    row = secure_row(db, principal, journey_id, now, write=True)
    service.require(frame['character_commitment'] == row['character_commitment'], 'not_found', 404)
    service.require(domain == 'gear' or opted_in(db, row), 'automatic_tracking_disabled', 409)
    pin = approved(db, row, domain)
    service.require(pin and all(frame[k] == pin[k] for k in ('game_build','producer','catalog_sha256')),
                    'unsupported_producer', 409)
    digest = sha256(service.encode(frame).encode()).hexdigest()
    prior = db.execute(select(operations).filter_by(journey_id=journey_id,
        operation_id=frame['operation_id'])).mappings().first()
    if prior:
        service.require(all(prior[k] == v for k,v in binding(row).items()), 'not_found', 404)
        service.require(prior['digest'] == digest, 'idempotency_conflict', 409)
    else:
        value = json.loads(row['state'])
        service.require(milestones.current(value, now) and frame['generation'] == value['generation'],
                        'inactive_generation', 409)
        generation = schema.generations
        began = db.execute(select(generation.c.created_at).filter_by(
            journey_id=journey_id, generation=frame['generation'])).scalar_one()
        observed = frame['observed_at']
        service.require(began <= observed <= now and now-observed < state.LEASE, 'stale_sample', 409)
        previous = db.execute(cursor_rows(row, domain, frame['generation']).order_by(
            operations.c.sequence.desc()).limit(1)).mappings().first()
        service.require(not previous or (frame['sequence'] > previous['sequence'] and observed >= previous['observed_at']),
                        'sequence_or_time_regression', 409)
        if domain == 'gear':
            slots = frame['slots']
            service.number(frame['job_id'], 1)
            service.number(frame['job_epoch'], 1)
            service.require(type(slots) is dict and set(slots) == set(SLOTS))
            for identity in slots.values():
                if identity is not None:
                    service.number(identity, 1, 2**31-1)
            service.require(frame['job_id'] == value['context']['job_id']
                and frame['job_epoch'] == value.get('companion_job_epoch')
                and observed >= value.get('companion_job_observed_at', now+1), 'job_context_changed', 409)
        else:
            ids = frame['positive_ids']
            allow, _ = approved_ids(domain)
            service.require(type(ids) is list and 0 < len(ids) <= 32
                and all(type(i) is int and i in allow for i in ids) and len(ids) == len(set(ids)),
                'unsupported_registration', 409)
            for identity in ids:
                entry = dict(journey_id=journey_id, domain=domain, record_id=identity, **binding(row))
                if not db.execute(select(positives.c.record_id).filter_by(**entry)).first():
                    db.execute(insert(positives).values(**entry, observed_at=observed))
        db.execute(insert(operations).values(journey_id=journey_id, **binding(row),
            **{k:frame[k] for k in ('operation_id','domain','generation','sequence','observed_at')},
            digest=digest, body=service.encode(frame) if domain == 'gear' else '{}'))
    return {'schema':'questlog.ffxiv-companion-receipt.v1', 'operation_id':frame['operation_id'],
            'domain':domain, 'sequence':frame['sequence']}
