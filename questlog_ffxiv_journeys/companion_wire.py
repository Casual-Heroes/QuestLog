"""Source-only read contract for future owner-bound Companion snapshots.

This module registers no route, grants no scope and does not ingest evidence.
"""
from .wire import obj

ROOT = "/api/v1/alfador-tracker/ffxiv/companion/"
CATEGORIES = ("mounts", "minions", "triple_triad_cards", "achievements", "orchestrion_rolls",
              "emotes", "hairstyles", "fashion_accessories", "bardings", "blue_magic")


def document():
    identity = {"type": "string", "pattern": "^[A-Za-z0-9_-]{22,64}$"}
    positive = {"type": "integer", "minimum": 1, "maximum": 2**53-1}
    integer = {**positive, "minimum": 0}

    def nullable(value):
        return {"anyOf": [value, {"type": "null"}]}

    states = ["complete", "partial", "unavailable", "restricted", "invalidated"]
    freshness = {"enum": ["fresh", "stale", "unknown"]}
    evidence = obj({
        "completeness": {"enum": states}, "freshness": freshness,
        "observed_at": nullable(integer),
        "patch": nullable({"type": "string", "pattern": "^[0-9]+\\.[0-9]+(?:\\.[0-9]+)?$"}),
        "source": {"enum": ["client_reported", "unavailable"]},
    })
    entry = obj({"record_id": positive, "learned": nullable({"type": "boolean"})})
    level = obj({"job_id": positive, "level": nullable({"type": "integer", "minimum": 1, "maximum": 1000})})
    forbidden = {"if": {"properties": {"evidence": {"properties": {
        "completeness": {"enum": ["unavailable", "restricted", "invalidated"]}}}}},
        "then": {"properties": {"snapshot_id": {"type": "null"}, "count": {"type": "null"},
                                 "results": {"maxItems": 0}, "next_offset": {"type": "null"}}}}
    partial = {"if": {"properties": {"evidence": {"properties": {
        "completeness": {"const": "partial"}}}}},
        "then": {"properties": {"count": {"type": "null"}}}}
    complete = {"if": {"properties": {"evidence": {"properties": {
        "completeness": {"const": "complete"}}}}},
        "then": {"properties": {"snapshot_id": identity, "count": integer}}}
    page_fields = {
        "journey_id": identity, "snapshot_id": nullable(identity),
        "offset": integer, "limit": {"type": "integer", "minimum": 1, "maximum": 100},
        "next_offset": nullable(integer), "count": nullable(integer),
        "evidence": evidence,
    }

    def page(schema, row, extra=None):
        return {**obj({**page_fields, **(extra or {}), "schema": {"const": schema},
                       "results": {"type": "array", "maxItems": 100, "items": row}}),
                "allOf": [forbidden, partial, complete]}

    def operation(schema, path_parameters=()):
        parameters = [
            {"name": name, "in": "path", "required": True, "schema": shape}
            for name, shape in path_parameters
        ]
        parameters += [{"name": name, "in": "query", "schema": spec} for name, spec in (
            ("offset", integer), ("limit", page_fields["limit"]), ("expected_snapshot_id", identity),
        )]
        return {"parameters": parameters, "security": [{"trackerBearer": []}],
                "x-required-scopes": ["tracker:journeys:read"],
                "responses": {
                    "200": {"description": "Private/no-store, scoped to the bound Journey.",
                            "content": {"application/json": {"schema": {"$ref": f"#/components/schemas/{schema}"}}}},
                    "403": {"description": "Current Tracker authorization rejected."},
                    "404": {"description": "No owner-visible Journey. Cross-owner and cross-character requests are opaque."},
                    "409": {"description": "Snapshot or character binding changed. Discard the current page set."},
                }}

    category = {"enum": list(CATEGORIES)}
    journey = (("journey_id", identity),)
    return {
        "openapi": "3.1.0", "info": {"title": "FFXIV Companion private snapshots", "version": "1.0.0"},
        "x-status": "source_only_no_registered_routes_or_verified_producer",
        "x-binding": "Derive owner, active Tracker grant, and explicit character binding from the canonical Journey. No caller-supplied character identifier.",
        "paths": {
            ROOT + "journeys/{journey_id}/jobs/": {"get": operation("JobPage", journey)},
            ROOT + "journeys/{journey_id}/collections/{category}/": {
                "get": operation("CollectionPage", (*journey, ("category", category))),
            },
        },
        "components": {"securitySchemes": {"trackerBearer": {"type": "http", "scheme": "bearer"}},
                       "schemas": {
                           "JobPage": page("questlog.ffxiv-companion-jobs.v1", level),
                           "CollectionPage": page("questlog.ffxiv-companion-collection.v1", entry, {"category": category}),
                       }},
    }
