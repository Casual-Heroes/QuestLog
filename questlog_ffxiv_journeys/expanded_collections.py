"""Owner-private positive collection observations from the direct FFXIV add-on."""

from functools import lru_cache
from hashlib import sha256
import json
from pathlib import Path
import time

from sqlalchemy import insert, select

from app.alfador_tracker import service as auth
from app.alfador_tracker.protocol import SCOPES, TrackerError, purpose_hash
from app.alfador_tracker.views import endpoint

from . import companion_tracking as tracking, schema, service, state, watchlist_producer as signing

SETTING = 'QUESTLOG_FFXIV_COLLECTION_PRODUCER'
ROOT = service.ROOT + 'collection-producer/'
STATE = ROOT + 'state/'
OBSERVATIONS = ROOT + 'observations/'
AUDIENCE = 'questlog.ffxiv-collection-producer.v1'
REQUEST = 'questlog.ffxiv-collection-producer-request.v1'
SCOPE = 'ffxiv:collections:write'
UNAVAILABLE = 'collection_upload_unavailable'
CATALOG_SHA256 = 'a1588ce63157d61d37c1f87414ca4e9c7c8e8bd30dfe701ba067776f5cabb68f'
DOMAINS = frozenset((
    'mounts', 'minions', 'achievements', 'emotes', 'blue_magic', 'chocobo_bardings',
    'fashion_accessories', 'hairstyles', 'beastmaster_bestiary',
))
PAGE_SIZE = 24


@lru_cache(maxsize=1)
def _catalog():
    try:
        raw = Path(__file__).with_name('expanded-collection-catalog.json').read_bytes()
        if sha256(raw).hexdigest() != CATALOG_SHA256:
            raise ValueError('catalog mismatch')
        root = json.loads(raw)
        if root['schema'] != 'questlog.ffxiv-private-collection-catalog.v1' or set(root['categories']) != DOMAINS:
            raise ValueError('unexpected catalog shape')
        return {
            domain: (entry['catalog_sha256'], dict(entry['rows']))
            for domain, entry in root['categories'].items()
        }
    except (OSError, ValueError, KeyError, TypeError):
        raise TrackerError('collection_catalog_unavailable', status=503) from None


def _definition(domain):
    service.require(isinstance(domain, str) and domain in DOMAINS, 'unsupported_collection', 404)
    return _catalog()[domain]


def _binding(request, db, path, *, lock):
    service.require(request.is_secure(), 'https_required', 403)
    binding = signing._binding(SETTING, UNAVAILABLE)
    claim = signing._signed_request(request, binding, path, int(time.time()),
                                    schema_name=REQUEST, audience=AUDIENCE, scope=SCOPE,
                                    unavailable=UNAVAILABLE)
    auth.rate(db, 'ffxiv-private-collections:' + binding.key_id, 30)
    db.commit()
    row = service.owned(db, binding.owner, binding.journey, lock=lock)
    now = int(time.time())
    try:
        current = signing._active(db, row, binding, claim, now, setup_collection=True)
    except TrackerError as error:
        if error.code == 'watchlist_upload_unavailable':
            raise TrackerError(UNAVAILABLE, status=403) from None
        raise
    service.require(tracking.available(db), UNAVAILABLE, 503)
    service.require(tracking.opted_in(db, row), 'automatic_tracking_disabled', 409)
    return binding, claim['body'], row, current, now


def _pinned(db, row, domain, binding, digest):
    pin = db.execute(select(tracking.pins).filter_by(
        journey_id=row['id'], domain=domain, catalog_sha256=digest,
        producer=binding.producer, game_build=binding.game_build,
    )).first()
    service.require(pin is not None, 'unsupported_producer', 409)


def _already_saved(db, row, domain):
    return dict((identity, observed) for _, identity, observed
                in tracking.registration_observations(db, row, domain))


def _prior_sequence(db, row, domain, generation):
    return db.execute(tracking.cursor_rows(row, domain, generation)
                      .order_by(tracking.operations.c.sequence.desc()).limit(1)).mappings().first()


@endpoint(['POST'], producer_lane='ffxiv-collections', body_max=8192)
def binding_state(request, db, _principal):
    binding, body, row, current, now = _binding(request, db, STATE, lock=False)
    service.exact(body, {'category'})
    domain = body['category']
    digest, catalog = _definition(domain)
    _pinned(db, row, domain, binding, digest)
    prior = _prior_sequence(db, row, domain, current['generation'])
    return {
        'schema': 'questlog.ffxiv-collection-producer-state.v1', 'category': domain,
        'server_now': now, 'generation': current['generation'], 'lease_until': current['lease_until'],
        'catalog_sha256': digest, 'last_sequence': prior['sequence'] if prior else 0,
        'registered_ids': sorted(_already_saved(db, row, domain).keys() & catalog.keys()),
    }


@endpoint(['POST'], producer_lane='ffxiv-collections', body_max=8192)
def observations(request, db, _principal):
    binding, body, row, current, now = _binding(request, db, OBSERVATIONS, lock=True)
    service.exact(body, {'category', 'catalog_sha256', 'generation', 'operation_id',
                         'sequence', 'observed_at', 'positive_ids'})
    domain = body['category']
    catalog_sha, catalog = _definition(domain)
    _pinned(db, row, domain, binding, catalog_sha)
    service.require(body['catalog_sha256'] == catalog_sha, 'unsupported_catalog', 409)
    operation = body['operation_id']
    service.uuid(operation)
    sequence = service.number(body['sequence'], 1, 2**31-1)
    observed = service.number(body['observed_at'], 1)
    identities = body['positive_ids']
    service.require(type(identities) is list and 0 < len(identities) <= 32
                    and all(type(identity) is int and identity in catalog for identity in identities)
                    and len(set(identities)) == len(identities), 'unsupported_registration', 409)
    fingerprint = sha256(service.encode(body).encode()).hexdigest()
    binding_values = tracking.binding(row)
    prior = db.execute(select(tracking.operations).filter_by(
        journey_id=row['id'], operation_id=operation,
    )).mappings().first()
    if prior is not None:
        service.require(all(prior[key] == value for key, value in binding_values.items()), 'not_found', 404)
        service.require(prior['digest'] == fingerprint, 'idempotency_conflict', 409)
    else:
        generation = current['generation']
        service.require(body['generation'] == generation, 'inactive_generation', 409)
        began = db.execute(select(schema.generations.c.created_at).filter_by(
            journey_id=row['id'], generation=generation,
        )).scalar_one_or_none()
        service.require(began is not None and began <= observed <= now and now-observed < state.LEASE,
                        'stale_sample', 409)
        latest = _prior_sequence(db, row, domain, generation)
        service.require(latest is None or (sequence > latest['sequence'] and observed >= latest['observed_at']),
                        'sequence_or_time_regression', 409)
        saved = _already_saved(db, row, domain)
        for identity in identities:
            if identity not in saved:
                db.execute(insert(tracking.positives).values(
                    journey_id=row['id'], domain=domain, record_id=identity, observed_at=observed, **binding_values,
                ))
        db.execute(insert(tracking.operations).values(
            journey_id=row['id'], operation_id=operation, domain=domain,
            generation=generation, sequence=sequence, observed_at=observed,
            digest=fingerprint, body='{}', **binding_values,
        ))
        # The endpoint has no bearer principal. Record the verified binding
        # once per new receipt, with a private, correlatable Journey target.
        auth.audit(db, 'ffxiv_collection_producer_write', 'allow',
                   purpose_hash('ffxiv-collection-audit-journey', binding.journey),
                   owner=binding.owner, grant=binding.grant, now=now)
    return {'schema': 'questlog.ffxiv-collection-producer-receipt.v1',
            'category': domain, 'sequence': sequence, 'operation_id': operation}


def project(db, row, category, page):
    """One saved projection for the owner website and Desktop."""
    digest, catalog = _definition(category)
    service.require(tracking.available(db), 'collection_unavailable', 503)
    saved = _already_saved(db, row, category)
    service.require(saved.keys() <= catalog.keys(), 'collection_catalog_unavailable', 503)
    ordered = sorted(saved, key=lambda identity: (catalog[identity].casefold(), identity))
    start = (page-1) * PAGE_SIZE
    return {
        'schema': 'questlog.ffxiv-private-collection.v1', 'journey_id': row['id'],
        'category': category, 'catalog_sha256': digest, 'page': page,
        'verified_count': len(ordered), 'has_next': start + PAGE_SIZE < len(ordered),
        'rows': [{'id': identity, 'name': catalog[identity], 'observed_at': saved[identity]}
                 for identity in ordered[start:start+PAGE_SIZE]],
    }


def has_category(db, row, category):
    return tracking.available(db) and db.execute(select(tracking.pins.c.domain).filter_by(
        journey_id=row['id'], domain=category,
    )).first() is not None


@endpoint(['GET'], scope=SCOPES[2], query=('category', 'page'))
def read(request, db, principal, journey_id):
    row = tracking.secure_row(db, principal, journey_id, int(time.time()))
    query = request.tracker_query
    raw_page = query.get('page', '1')
    service.require(raw_page.isascii() and raw_page.isdecimal() and len(raw_page) <= 4 and
                    1 <= int(raw_page) <= 1000, 'invalid_page')
    category = query.get('category')
    _definition(category)
    service.require(has_category(db, row, category), 'collection_unavailable', 404)
    return project(db, row, category, int(raw_page))
