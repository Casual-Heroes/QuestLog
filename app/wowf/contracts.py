"""Closed machine-readable contracts for the unregistered WoW Forever lane."""
from copy import deepcopy

from app.alfador_ai.protocol import Denied


def _closed(properties, required=None):
    return {"type": "object", "additionalProperties": False,
        "properties": properties, "required": list(properties) if required is None else required}


def _nullable(schema):
    return {"oneOf": [schema, {"type": "null"}]}


def argument_schema():
    from .quest_research import argument_schema as schema
    return schema()


def _zone_schema():
    return _closed({"area_id": {"const": 132}, "name": {"const": "Coldridge Valley"},
        "ui_map_id": {"const": 1426}})


def _xp_schema(verified):
    return _closed({
        "source_amount": {"type": "integer", "minimum": 0, "maximum": 10000000},
        "effective_amount": {"type": "null"},
        "player_level": {"type": "integer", "minimum": 1, "maximum": 60},
        "ruleset": {"const": "wow_forever"}, "scaling": {"const": "unknown"},
        "bonuses": {"const": "unknown"}, "independently_verified_for_build": {"const": verified},
    })


def _provenance_schema():
    return _closed({
        "provider": {"const": "Forever Database"},
        "source_labels": {"type": "array", "minItems": 1, "maxItems": 8,
            "uniqueItems": True, "items": {"type": "string", "enum": ["questie", "vmangos"]}},
    })


def _known_record(status, reason, verified):
    return _closed({
        "quest_id": {"type": "integer", "minimum": 1, "maximum": 10000000},
        "status": {"const": status}, "reason": {"const": reason},
        "name": {"type": "string", "minLength": 1, "maxLength": 191},
        "quest_level": {"type": "integer", "minimum": 1, "maximum": 60},
        "minimum_level": {"type": "integer", "minimum": 1, "maximum": 60},
        "prerequisite_ids": {"type": "array", "maxItems": 32, "uniqueItems": True,
            "items": {"type": "integer", "minimum": 1, "maximum": 10000000}},
        "next_quest_ids": {"type": "array", "maxItems": 32, "uniqueItems": True,
            "items": {"type": "integer", "minimum": 1, "maximum": 10000000}},
        "zone": _zone_schema(), "reward_xp": _xp_schema(verified),
        "provenance": _provenance_schema(),
    })


def _missing_record(status, reason):
    return _closed({
        "quest_id": {"type": "integer", "minimum": 1, "maximum": 10000000},
        "status": {"const": status}, "reason": {"const": reason},
        "name": {"type": "null"}, "quest_level": {"type": "null"},
        "minimum_level": {"type": "null"}, "prerequisite_ids": {"type": "null"},
        "next_quest_ids": {"type": "null"}, "zone": {"type": "null"},
        "reward_xp": {"type": "null"}, "provenance": {"type": "null"},
    })


def record_schema():
    return {"oneOf": [
        _known_record("supported", "verified_exact_build", True),
        _known_record("ambiguous", "source_match_exact_client_build_unverified", False),
        _missing_record("unknown", "not_in_pinned_pilot_source"),
        _missing_record("unsupported", "outside_requested_zone"),
    ]}


def _release_schema():
    return _closed({
        "id": {"const": "server-a-wowf-pilot-20261118-source01"},
        "game": {"const": "wow_forever"}, "client_version": {"const": "1.60.1"},
        "client_build": {"const": 70959}, "interface": {"const": 16001},
        "locale": {"const": "enUS"}, "compatibility": {"const": "unverified_exact_build"},
        "reason": {"type": "string", "minLength": 1, "maxLength": 256},
        "source_digest": {"const": "2f002ddf8f0a1ee51509db2748b4bc2fafe112cefc4dd612e0ffbe866a05dcfd"},
    })


def _source_schema():
    shard = _closed({"path": {"type": "string", "pattern": "^/data/forever/quest/[12]\\.json$", "maxLength": 64},
        "sha256": {"type": "string", "pattern": "^[a-f0-9]{64}$"}})
    return _closed({
        "provider": {"const": "Forever Database"}, "origin": {"const": "https://data.morthen.net"},
        "repository": {"const": "https://github.com/Stein-N/WoW-Quest-Database"},
        "repository_tag": {"const": "v0.1.6"},
        "repository_commit": {"const": "8153cf7536636208c91bc88e34082d1dc1bdeac0"},
        "license": {"const": "GPL-3.0"}, "captured_at": {"const": "2026-11-19T04:01:27Z"},
        "provider_meta_sha256": {"const": "1afefb8d7de145cc51f9912a51d6e70dee2bec1b7f1b8d7581378c82e4aa59ae"},
        "provider_shards": {"type": "array", "minItems": 2, "maxItems": 2, "items": shard},
        "upstream": _closed({"questie": {"const": "5c094f6 2026-10-25"},
            "vmangos": {"const": "db-sqlite-70e38cd (2026-11-17)"}}),
    })


def result_schema():
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": "https://questlog.casual-heroes.com/contracts/wowf/quest-lookup-result.v1.json",
        **_closed({
            "schema": {"const": "questlog.wowf.quest-lookup-result.v1"},
            "game": {"const": "wow_forever"}, "operation": {"const": "wowf-quest-lookup"},
            "classification": {"const": "public_reference"}, "release": _release_schema(),
            "source": _source_schema(), "requested_zone": _closed({"ui_map_id": {"const": 1426}}),
            "results": {"type": "array", "minItems": 1, "maxItems": 50, "items": record_schema()},
            "complete": {"const": False}, "live_availability": {"const": "unknown"},
            "character_authority": {"const": False}, "leveling_advice_ready": {"const": False},
            "travel_time": {"type": "null"}, "objective_time": {"type": "null"},
            "turn_in_time": {"type": "null"}, "xp_per_minute": {"type": "null"},
            "untrusted_data": {"const": True},
        })
    }


def validate_result(value):
    from jsonschema import Draft202012Validator
    validator = Draft202012Validator(result_schema())
    if not validator.is_valid(value):
        raise Denied("source_contract_violation", 503)


def openapi_document():
    identifier = {"type": "string", "pattern": "^[A-Za-z0-9_-]{43}$"}
    digest = {"type": "string", "pattern": "^[a-f0-9]{64}$"}
    uuid = {"type": "string", "format": "uuid"}
    authorization = _closed({"token": {"type": "string", "pattern": "^[A-Za-z0-9_-]{43,512}$"},
        "device_id": {"type": "string", "pattern": "^[A-Za-z0-9._:-]{1,128}$"},
        "audience": {"const": "alfador.core.ai.v1"}})
    release = _closed({"game": {"const": "wow_forever"}, "version": {"type": "string", "minLength": 1, "maxLength": 80},
        "data_digest": digest, "calculator_digest": digest, "binding_digest": digest})
    resource = _closed({"handle": identifier, "kind": {"type": "string", "minLength": 1, "maxLength": 40},
        "read_revision": digest})
    execute = _closed({"session_id": identifier, "call_key": uuid,
        "operation": {"const": "wowf-quest-lookup"}, "arguments": argument_schema()})
    outer_request = _closed({"authorization": {"$ref": "#/components/schemas/IntrospectionRequest"},
        "request": {"$ref": "#/components/schemas/ResearchExecuteWowf"}})
    receipt = _closed({
        "schema": {"const": "questlog.ai-research-result.v1"}, "session_id": identifier,
        "grant_id": identifier, "subject_id": identifier,
        "device_id": {"type": "string", "minLength": 1, "maxLength": 128},
        "game": {"const": "wow_forever"}, "release": release, "call_key": uuid,
        "operation": {"const": "wowf-quest-lookup"},
        "resources": {"type": "array", "maxItems": 0, "items": resource},
        "result_digest": digest, "data": {"$ref": "#/components/schemas/WowfQuestLookupResult"},
        "untrusted_data": {"const": True},
    })
    error = _closed({"error": {"type": "string", "minLength": 1, "maxLength": 64},
        "request_id": {"type": "string", "pattern": "^[A-Za-z0-9_-]{43,512}$"}})
    responses = {"200": {"description": "No-store typed untrusted public reference receipt",
        "headers": {"Cache-Control": {"schema": {"type": "string", "const": "no-store"}}},
        "content": {"application/json": {"schema": {"$ref": "#/components/schemas/ResearchResultWowf"}}}}}
    responses.update({str(code): {"description": "Typed fail-closed error",
        "content": {"application/json": {"schema": {"$ref": "#/components/schemas/Error"}}}}
        for code in (400, 401, 403, 409, 413, 429, 503)})
    post = {
        "operationId": "aiResearchWowfQuestLookupCandidate", "security": [{"CoreMutualTLS": []}],
        "x-required-scopes": ["ai:conversation", "ai:research"],
        "requestBody": {"required": True, "content": {"application/json": {
            "schema": {"$ref": "#/components/schemas/OuterRequestWowf"}}}},
        "responses": responses,
    }
    return {
        "openapi": "3.1.0",
        "info": {"title": "QuestLog WoW Forever quest lookup candidate", "version": "1.0.0",
            "description": "Source-only integration contract; registration and live advertisement disabled."},
        "servers": [{"url": "https://questlog.casual-heroes.com"}],
        "x-status": "source_candidate_registration_disabled",
        "x-questlog-discovery-candidate": {
            "game": "wow_forever", "module_key": "wowf", "operation": "wowf-quest-lookup",
            "registered": False, "advertised_live": False,
            "execute_path": "/api/v1/alfador-ai/research/execute/",
            "source_sha256": "2f002ddf8f0a1ee51509db2748b4bc2fafe112cefc4dd612e0ffbe866a05dcfd",
        },
        "paths": {"/api/v1/alfador-ai/research/execute/": {"post": post}},
        "components": {"securitySchemes": {"CoreMutualTLS": {"type": "mutualTLS"}}, "schemas": {
            "IntrospectionRequest": authorization, "WowfQuestArguments": argument_schema(),
            "WowfQuestLookupResult": result_schema(), "ResearchExecuteWowf": execute,
            "OuterRequestWowf": outer_request, "ResearchResultWowf": receipt, "Error": error,
        }},
    }


def schema_documents():
    return {"result": deepcopy(result_schema()), "openapi": deepcopy(openapi_document())}
