"""Positive-only FFXIV milestone ingest for an already authorized Journey."""
from functools import lru_cache
from hashlib import sha256
import json
from pathlib import Path
import time

from jsonschema import Draft202012Validator
from sqlalchemy import BigInteger, Boolean, Column, MetaData, String, Table, Text, func, insert, inspect, or_, select, text, update

from app.alfador_tracker.protocol import PLAY_CONTROL_SCOPE, PLAY_PROGRESS_SCOPE, SCOPES
from . import schema, service, state

DOMAINS = {
    "relic_milestones": ("achievement_id", "achievement_complete", "earned"),
    "seasonal_events": ("achievement_id", "achievement_complete", "completed"),
    "orchestrions": ("orchestrion_id", "orchestrion_registered", "registered"),
}
metadata = MetaData()


def column(name, width, primary=False):
    return Column(name, String(width), nullable=False, primary_key=primary)


pins = Table("web_ffxiv_milestone_producers", metadata,
    column("journey_id", 64, True), column("domain", 32, True), column("game_build", 64),
    column("producer", 64), column("catalog_sha256", 64), Column("enabled", Boolean, nullable=False),
    Column("ids", Text, nullable=False), **schema.OPTIONS)
cursors = Table("web_ffxiv_milestone_cursors", metadata,
    column("journey_id", 64, True), column("domain", 32, True), column("generation", 32, True),
    Column("sequence", BigInteger, nullable=False), Column("observed_at", BigInteger, nullable=False), **schema.OPTIONS)
records = Table("web_ffxiv_milestones", metadata,
    column("journey_id", 64, True), column("domain", 32, True), Column("record_id", BigInteger, primary_key=True),
    column("grant_id", 64), column("character_commitment", 64), column("generation", 32),
    Column("observed_at", BigInteger, nullable=False), **schema.OPTIONS)
receipts = Table("web_ffxiv_milestone_receipts", metadata,
    column("journey_id", 64, True), column("operation_id", 36, True), column("digest", 64),
    column("grant_id", 64), column("character_commitment", 64),
    Column("revision", BigInteger, nullable=False), Column("receipt", Text, nullable=False), **schema.OPTIONS)
DATA = Path(__file__).with_name("data")
CATALOG_PIN = "6bbe88782b47de7a08b836598761da3be2d3f17956d98b0fe8d5e90e12b74fa7"


@lru_cache(maxsize=1)
def contract():
    raw = (DATA / "collection-milestone-catalog.json").read_bytes()
    service.require(sha256(raw).hexdigest() == CATALOG_PIN, "catalog_mismatch", 503)
    catalog = json.loads(raw)
    schemas = json.loads((DATA / "wire-schema.json").read_bytes())
    return {domain: {row[key]: row for row in catalog[domain]} for domain, (key, _, _) in DOMAINS.items()}, schemas


def available(db):
    checker = inspect(db.connection())
    return all(checker.has_table(table.name) for table in metadata.sorted_tables)


def authorized(db, owner, journey, now, *, principal=None, write=False):
    service.require(available(db), "not_found", 404)
    service.policy(db, owner)
    row = service.owned(db, owner, journey, lock=write)
    service.require(row["source_id"] is not None and row["character_commitment"]
                    and (principal is None or row["grant_id"] == principal.grant)
                    and service.source_authorized(db, row, now, also_required=(PLAY_PROGRESS_SCOPE,)),
                    "not_found", 404)
    if principal is not None:
        service.authorize(db, principal, SCOPES[2], now)
    parent = db.execute(text("SELECT ended_at FROM sl_collection_sessions "
                             "WHERE id=:source AND user_id=:owner AND game='ffxiv' "
                             "AND COALESCE(is_archived,0)!=2"),
                        {"source": row["source_id"], "owner": owner}).first()
    service.require(parent is not None, "not_found", 404)
    if write:
        for scope in (PLAY_CONTROL_SCOPE, PLAY_PROGRESS_SCOPE):
            service.authorize(db, principal, scope, now, setup_journey=journey, setup_collection=True)
        service.require(parent[0] is None, "journey_completed", 409)
    return row


def producer_rows(db, journey):
    return {row["domain"]: row for row in db.execute(select(pins).where(
        pins.c.journey_id == journey, pins.c.enabled.is_(True),
        pins.c.catalog_sha256 == CATALOG_PIN)).mappings()}


def current(value, now):
    return (value["status"] == "tracking" and value["context"] is not None
            and value["generation"] is not None and now < value["lease_until"])


def scope_columns(table, journey, domain):
    return (table.c.journey_id == journey, table.c.domain == domain)


def cursor(db, row, domain, value):
    query = select(cursors).where(*scope_columns(cursors, row["id"], domain),
        cursors.c.generation == value["generation"])
    return db.execute(query).mappings().first()


def discover(db, principal, journey, now):
    row = authorized(db, principal.owner, journey, now, principal=principal)
    value = json.loads(row["state"])
    active = current(value, now)
    domains = {}
    for domain, pin in producer_rows(db, journey).items():
        previous = cursor(db, row, domain, value) if active else None
        domains[domain] = {"game_build": pin["game_build"], "producer": pin["producer"],
                           "last_sequence": previous["sequence"] if previous else 0}
    return {"schema": "questlog.ffxiv.collection-milestone-discovery.v1",
            "journey_id": journey, "catalog_sha256": CATALOG_PIN, "batch_limit": 32,
            "generation": value["generation"] if active else None, "domains": domains}


def write(db, principal, journey, frame, now):
    catalog, contracts = contract()
    service.require(Draft202012Validator(contracts["write_request"]).is_valid(frame))
    service.uuid(frame["operation_id"])
    service.number(frame["observed_at"])
    service.number(frame["sequence"], 1, 2147483647)
    ids = frame["positive_ids"]
    service.require(all(type(item) is int for item in ids))
    row = authorized(db, principal.owner, journey, now, principal=principal, write=True)
    domain = frame["domain"]
    pin = producer_rows(db, journey).get(domain)
    service.require(frame["character_commitment"] == row["character_commitment"], "not_found", 404)
    service.require(frame["catalog_sha256"] == CATALOG_PIN, "catalog_mismatch", 409)
    service.require(pin is not None and all(frame[key] == pin[key] for key in ("game_build", "producer")),
                    "unsupported_producer", 409)
    service.require(set(ids) <= catalog[domain].keys(), "unknown_catalog_identity")
    service.require(set(ids) <= set(json.loads(pin["ids"])), "unsupported_producer_identity", 409)
    operation = frame["operation_id"]
    digest = sha256(service.encode(frame).encode()).hexdigest()
    identity = {"grant_id": row["grant_id"], "character_commitment": row["character_commitment"]}
    prior_query = select(receipts).where(receipts.c.journey_id == journey)
    prior = db.execute(prior_query.where(receipts.c.operation_id == operation)).mappings().first()
    if prior:
        service.require(all(prior[key] == identity[key] for key in identity), "not_found", 404)
        service.require(prior["digest"] == digest, "idempotency_conflict", 409)
        return json.loads(prior["receipt"])

    value = json.loads(row["state"])
    generation, observed_at, sequence = (frame[key] for key in ("generation", "observed_at", "sequence"))
    service.require(current(value, now) and generation == value["generation"], "inactive_generation", 409)
    began = db.execute(select(schema.generations.c.created_at).where(
        schema.generations.c.journey_id == journey, schema.generations.c.generation == generation)).scalar_one()
    service.require(began <= observed_at <= now and now-observed_at < state.LEASE, "stale_sample", 409)
    previous = cursor(db, row, domain, value)
    sequence_values = {"sequence": sequence, "observed_at": observed_at}
    if previous:
        service.require(sequence > previous["sequence"] and observed_at >= previous["observed_at"],
                        "sequence_or_time_regression", 409)
        db.execute(update(cursors).where(*scope_columns(cursors, journey, domain),
            cursors.c.generation == generation).values(**sequence_values))
    else:
        db.execute(insert(cursors).values(journey_id=journey, domain=domain, generation=generation, **sequence_values))
    for item in ids:
        key = (*scope_columns(records, journey, domain), records.c.record_id == item)
        fields = {**identity, "generation": generation, "observed_at": observed_at}
        existing = db.execute(select(records.c.record_id).where(*key)).first()
        if existing:
            db.execute(update(records).where(*key).values(**fields))
        else:
            db.execute(insert(records).values(journey_id=journey, domain=domain, record_id=item, **fields))
    revision = db.execute(select(func.max(receipts.c.revision)).where(
        receipts.c.journey_id == journey)).scalar_one() or 0
    result = {"operation_id": operation, "status": "recorded" if ids else "no_positive_evidence",
              "collection_revision": revision + 1}
    db.execute(insert(receipts).values(journey_id=journey, operation_id=operation,
        digest=digest, revision=revision+1, receipt=service.encode(result), **identity))
    return result


def project(db, row, now):
    journey = row["id"]
    value = json.loads(row["state"])
    active = current(value, now)
    result = {"schema": "questlog.ffxiv.collection-milestone-read.v1",
              "journey_id": journey, "catalog_sha256": CATALOG_PIN}
    result.update({domain: [] for domain in DOMAINS})
    catalog, _ = contract()
    entries = db.execute(select(records).where(records.c.journey_id == journey,
        or_(records.c.grant_id == row["grant_id"], records.c.domain == "relic_milestones"),
        records.c.character_commitment == row["character_commitment"]).order_by(records.c.record_id)).mappings()
    allowed = producer_rows(db, journey)
    for entry in entries:
        domain = entry["domain"]
        if domain not in allowed or domain not in catalog or entry["record_id"] not in catalog[domain]:
            continue
        _, signal, meaning = DOMAINS[domain]
        stamp = entry["observed_at"]
        # A previous connection's earned milestone is historical evidence.
        fresh = (active and entry["grant_id"] == row["grant_id"]
                 and entry["generation"] == value["generation"] and 0 <= now-stamp < state.LEASE)
        result[domain].append({"record_id": entry["record_id"], "source": signal, "state": meaning,
                               "observed_at": stamp, "freshness": "fresh" if fresh else "historical"})
    return result


def read(db, principal, journey, now):
    return project(db, authorized(db, principal.owner, journey, now, principal=principal), now)


def owner_panel(db, canonical):
    if not available(db):
        return None
    owner = canonical["user_id"]
    source = schema.journeys
    row = db.execute(select(source).where(source.c.owner_id == owner,
        source.c.source_id == canonical["id"])).mappings().first()
    if row is None or not service.source_authorized(db, row, int(time.time()), also_required=(PLAY_PROGRESS_SCOPE,)):
        return None
    now = int(time.time())
    if not producer_rows(db, row["id"]):
        return None
    catalog, _ = contract()
    entries = project(db, row, now)
    result = {}
    for domain in DOMAINS:
        result[domain] = []
        for item in entries[domain]:
            named = catalog[domain][item["record_id"]]
            if domain == "relic_milestones":
                if item["record_id"] == 2857 and named["item_ids"] == [33462, 33479]:
                    name = "Blade’s Honor and Blade’s Fortitude"
                else:
                    name = f"{named['family'].title()} · {named['job']} · Step {named['step']}"
            elif domain == "seasonal_events":
                name = named["quest_name"]
            else:
                name = named["name"]
            result[domain].append({**item, "name": name})
    return result
