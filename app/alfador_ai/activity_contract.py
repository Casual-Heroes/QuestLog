"""Closed versioned wire schemas. No runtime dependency on deployment proposals."""
import json

def document():
    return json.loads(r'''{
  "openapi": "3.1.0",
  "info": {
    "title": "Independent AI delegated Steam activity",
    "version": "1.0.1",
    "description": "Implemented contract 1.0.1. Issuance requires explicit compatibility registration; discovery reports its effective gate."
  },
  "x-status": "implemented_gated",
  "servers": [
    {
      "url": "https://questlog.casual-heroes.com"
    }
  ],
  "paths": {
    "/api/v1/alfador-ai/steam-activity/": {
      "post": {
        "operationId": "alfadorAIActivityRead",
        "security": [
          {
            "CoreMutualTLS": []
          }
        ],
        "description": "Fixed mTLS workload plus body-bound owner grant; no query, cookies, Origin, Authorization/identity overrides. Private activity listener only.",
        "requestBody": {
          "required": true,
          "content": {
            "application/json": {
              "schema": {
                "$ref": "#/components/schemas/Request"
              }
            }
          }
        },
        "responses": {
          "200": {
            "description": "Authorized minimal activity or unknown/denied Steam state",
            "headers": {
              "Cache-Control": {
                "schema": {
                  "const": "private, no-store"
                }
              }
            },
            "content": {
              "application/json": {
                "schema": {
                  "$ref": "#/components/schemas/Receipt"
                }
              }
            }
          },
          "400": {
            "description": "Malformed request",
            "headers": {
              "Cache-Control": {
                "schema": {
                  "const": "private, no-store"
                }
              }
            },
            "content": {
              "application/json": {
                "schema": {
                  "$ref": "#/components/schemas/Error"
                }
              }
            }
          },
          "401": {
            "description": "Invalid grant/device/audience/expiry/revocation",
            "headers": {
              "Cache-Control": {
                "schema": {
                  "const": "private, no-store"
                }
              }
            },
            "content": {
              "application/json": {
                "schema": {
                  "$ref": "#/components/schemas/Error"
                }
              }
            }
          },
          "403": {
            "description": "Workload/scope/feature denied; no activity",
            "headers": {
              "Cache-Control": {
                "schema": {
                  "const": "private, no-store"
                }
              }
            },
            "content": {
              "application/json": {
                "schema": {
                  "$ref": "#/components/schemas/Error"
                }
              }
            }
          },
          "413": {
            "description": "Body exceeds 4096 bytes",
            "headers": {
              "Cache-Control": {
                "schema": {
                  "const": "private, no-store"
                }
              }
            },
            "content": {
              "application/json": {
                "schema": {
                  "$ref": "#/components/schemas/Error"
                }
              }
            }
          },
          "415": {
            "description": "JSON required",
            "headers": {
              "Cache-Control": {
                "schema": {
                  "const": "private, no-store"
                }
              }
            },
            "content": {
              "application/json": {
                "schema": {
                  "$ref": "#/components/schemas/Error"
                }
              }
            }
          },
          "429": {
            "description": "Owner throttle after authorization is a bound unknown receipt; earlier throttle is error only",
            "headers": {
              "Retry-After": {
                "schema": {
                  "type": "integer",
                  "minimum": 1,
                  "maximum": 60
                }
              }
            },
            "content": {
              "application/json": {
                "schema": {
                  "oneOf": [
                    {
                      "$ref": "#/components/schemas/Receipt"
                    },
                    {
                      "$ref": "#/components/schemas/Error"
                    }
                  ]
                }
              }
            }
          },
          "503": {
            "description": "Authorized upstream failure is a bound unknown receipt; authorization failure is error only",
            "headers": {
              "Retry-After": {
                "schema": {
                  "type": "integer",
                  "minimum": 1,
                  "maximum": 60
                }
              }
            },
            "content": {
              "application/json": {
                "schema": {
                  "oneOf": [
                    {
                      "$ref": "#/components/schemas/Receipt"
                    },
                    {
                      "$ref": "#/components/schemas/Error"
                    }
                  ]
                }
              }
            }
          }
        }
      }
    }
  },
  "components": {
    "securitySchemes": {
      "CoreMutualTLS": {
        "type": "mutualTLS",
        "description": "Dedicated client CA/CRL, clientAuth EKU, exact workload URI SAN; preserve HTTPS hostname; operator-pinned direct origin"
      }
    },
    "schemas": {
      "Request": {
        "type": "object",
        "additionalProperties": false,
        "properties": {
          "token": {
            "type": "string",
            "pattern": "^[A-Za-z0-9_-]{43,512}$"
          },
          "device_id": {
            "type": "string",
            "pattern": "^[A-Za-z0-9._:-]{1,128}$"
          },
          "audience": {
            "const": "alfador.core.ai.v1"
          }
        },
        "required": [
          "token",
          "device_id",
          "audience"
        ]
      },
      "IntrospectionActiveV1": {
        "type": "object",
        "additionalProperties": false,
        "properties": {
          "schema": {
            "const": "questlog.alfador-ai.introspection.v1"
          },
          "active": {
            "const": true
          },
          "iss": {
            "const": "https://questlog.casual-heroes.com"
          },
          "aud": {
            "const": "alfador.core.ai.v1"
          },
          "client_id": {
            "type": "string",
            "const": "alfador-ai-windows"
          },
          "subject_id": {
            "type": "string",
            "pattern": "^[A-Za-z0-9_-]{22,128}$"
          },
          "grant_id": {
            "type": "string",
            "pattern": "^[A-Za-z0-9_-]{22,128}$"
          },
          "device_id": {
            "type": "string",
            "pattern": "^[A-Za-z0-9._:-]{1,128}$"
          },
          "consent_version": {
            "const": "alfador-ai-connect-v1"
          },
          "issued_at": {
            "type": "integer",
            "minimum": 0
          },
          "expires_at": {
            "type": "integer",
            "minimum": 0
          },
          "scopes": {
            "type": "array",
            "uniqueItems": true,
            "minItems": 1,
            "maxItems": 2,
            "items": {
              "enum": [
                "ai:conversation",
                "ai:observations"
              ]
            },
            "contains": {
              "const": "ai:conversation"
            }
          },
          "resources": {
            "type": "array",
            "maxItems": 0
          }
        },
        "required": [
          "schema",
          "active",
          "iss",
          "aud",
          "client_id",
          "subject_id",
          "grant_id",
          "device_id",
          "consent_version",
          "issued_at",
          "expires_at",
          "scopes",
          "resources"
        ]
      },
      "IntrospectionInactive": {
        "type": "object",
        "additionalProperties": false,
        "properties": {
          "active": {
            "const": false
          }
        },
        "required": [
          "active"
        ]
      },
      "IntrospectionActiveV2": {
        "type": "object",
        "additionalProperties": false,
        "properties": {
          "schema": {
            "const": "questlog.alfador-ai.introspection.v2"
          },
          "active": {
            "const": true
          },
          "iss": {
            "const": "https://questlog.casual-heroes.com"
          },
          "aud": {
            "const": "alfador.core.ai.v1"
          },
          "client_id": {
            "type": "string",
            "const": "alfador-ai-windows"
          },
          "subject_id": {
            "type": "string",
            "pattern": "^[A-Za-z0-9_-]{22,128}$"
          },
          "grant_id": {
            "type": "string",
            "pattern": "^[A-Za-z0-9_-]{22,128}$"
          },
          "device_id": {
            "type": "string",
            "pattern": "^[A-Za-z0-9._:-]{1,128}$"
          },
          "consent_version": {
            "const": "alfador-ai-connect-v2"
          },
          "issued_at": {
            "type": "integer",
            "minimum": 0
          },
          "expires_at": {
            "type": "integer",
            "minimum": 0
          },
          "scopes": {
            "type": "array",
            "uniqueItems": true,
            "minItems": 1,
            "maxItems": 3,
            "items": {
              "enum": [
                "ai:conversation",
                "ai:observations",
                "ai:activity:read"
              ]
            },
            "contains": {
              "const": "ai:conversation"
            }
          },
          "resources": {
            "type": "array",
            "maxItems": 0
          }
        },
        "required": [
          "schema",
          "active",
          "iss",
          "aud",
          "client_id",
          "subject_id",
          "grant_id",
          "device_id",
          "consent_version",
          "issued_at",
          "expires_at",
          "scopes",
          "resources"
        ]
      },
      "AuthorizeRequestV2": {
        "type": "object",
        "additionalProperties": false,
        "properties": {
          "client_id": {
            "type": "string",
            "const": "alfador-ai-windows"
          },
          "response_type": {
            "const": "code"
          },
          "redirect_uri": {
            "type": "string",
            "pattern": "^http://127\\.0\\.0\\.1:[0-9]{4,5}/alfador-ai/callback$",
            "maxLength": 200,
            "description": "Canonical decimal port 1024..65535 only. Identical URI required at exchange."
          },
          "scope": {
            "type": "string",
            "enum": [
              "ai:conversation",
              "ai:conversation ai:observations",
              "ai:conversation ai:activity:read",
              "ai:conversation ai:observations ai:activity:read"
            ]
          },
          "state": {
            "type": "string",
            "pattern": "^[A-Za-z0-9_-]{43,128}$"
          },
          "code_challenge": {
            "type": "string",
            "pattern": "^[A-Za-z0-9_-]{43}$"
          },
          "code_challenge_method": {
            "const": "S256"
          },
          "device_id": {
            "type": "string",
            "pattern": "^[A-Za-z0-9._:-]{1,128}$"
          },
          "consent_version": {
            "const": "alfador-ai-connect-v2"
          }
        },
        "required": [
          "client_id",
          "response_type",
          "redirect_uri",
          "scope",
          "state",
          "code_challenge",
          "code_challenge_method",
          "device_id",
          "consent_version"
        ]
      },
      "TokenResponseV1": {
        "type": "object",
        "additionalProperties": false,
        "properties": {
          "access_token": {
            "type": "string",
            "pattern": "^[A-Za-z0-9_-]{43,512}$"
          },
          "refresh_token": {
            "type": "string",
            "pattern": "^[A-Za-z0-9_-]{43,512}$"
          },
          "token_type": {
            "const": "Bearer"
          },
          "expires_in": {
            "type": "integer",
            "minimum": 1,
            "maximum": 600
          },
          "issued_at": {
            "type": "integer",
            "minimum": 0
          },
          "expires_at": {
            "type": "integer",
            "minimum": 0
          },
          "scope": {
            "type": "string",
            "enum": [
              "ai:conversation",
              "ai:conversation ai:observations"
            ]
          },
          "refresh_idle_expires_at": {
            "type": "integer",
            "minimum": 0
          },
          "refresh_absolute_expires_at": {
            "type": "integer",
            "minimum": 0
          }
        },
        "required": [
          "access_token",
          "refresh_token",
          "token_type",
          "expires_in",
          "issued_at",
          "expires_at",
          "scope",
          "refresh_idle_expires_at",
          "refresh_absolute_expires_at"
        ]
      },
      "TokenResponseV2": {
        "type": "object",
        "additionalProperties": false,
        "properties": {
          "access_token": {
            "type": "string",
            "pattern": "^[A-Za-z0-9_-]{43,512}$"
          },
          "refresh_token": {
            "type": "string",
            "pattern": "^[A-Za-z0-9_-]{43,512}$"
          },
          "token_type": {
            "const": "Bearer"
          },
          "expires_in": {
            "type": "integer",
            "minimum": 1,
            "maximum": 600
          },
          "issued_at": {
            "type": "integer",
            "minimum": 0
          },
          "expires_at": {
            "type": "integer",
            "minimum": 0
          },
          "scope": {
            "type": "string",
            "enum": [
              "ai:conversation",
              "ai:conversation ai:observations",
              "ai:conversation ai:activity:read",
              "ai:conversation ai:observations ai:activity:read"
            ]
          },
          "refresh_idle_expires_at": {
            "type": "integer",
            "minimum": 0
          },
          "refresh_absolute_expires_at": {
            "type": "integer",
            "minimum": 0
          },
          "consent_version": {
            "const": "alfador-ai-connect-v2"
          }
        },
        "required": [
          "access_token",
          "refresh_token",
          "token_type",
          "expires_in",
          "issued_at",
          "expires_at",
          "scope",
          "refresh_idle_expires_at",
          "refresh_absolute_expires_at",
          "consent_version"
        ]
      },
      "Game": {
        "type": "object",
        "additionalProperties": false,
        "properties": {
          "steam_app_id": {
            "type": "integer",
            "minimum": 1,
            "maximum": 4294967295
          },
          "display_name": {
            "type": [
              "string",
              "null"
            ],
            "maxLength": 255
          },
          "questlog_game_id": {
            "type": [
              "string",
              "null"
            ],
            "maxLength": 64
          },
          "questlog_game_candidates": {
            "type": "array",
            "uniqueItems": true,
            "maxItems": 32,
            "items": {
              "type": "string",
              "pattern": "^[a-z][a-z0-9_]{0,63}$"
            }
          },
          "mapping": {
            "enum": [
              "supported",
              "ambiguous",
              "unsupported"
            ]
          }
        },
        "required": [
          "steam_app_id",
          "display_name",
          "questlog_game_id",
          "questlog_game_candidates",
          "mapping"
        ],
        "allOf": [
          {
            "if": {
              "properties": {
                "mapping": {
                  "const": "ambiguous"
                }
              }
            },
            "then": {
              "properties": {
                "questlog_game_id": {
                  "type": "null"
                },
                "questlog_game_candidates": {
                  "minItems": 2
                }
              }
            }
          },
          {
            "if": {
              "properties": {
                "mapping": {
                  "const": "unsupported"
                }
              }
            },
            "then": {
              "properties": {
                "questlog_game_id": {
                  "type": "null"
                },
                "questlog_game_candidates": {
                  "maxItems": 0
                }
              }
            }
          },
          {
            "if": {
              "properties": {
                "mapping": {
                  "const": "supported"
                }
              }
            },
            "then": {
              "properties": {
                "questlog_game_id": {
                  "type": "string"
                },
                "questlog_game_candidates": {
                  "minItems": 1,
                  "maxItems": 1
                }
              }
            }
          }
        ]
      },
      "Activity": {
        "type": "object",
        "additionalProperties": false,
        "properties": {
          "schema": {
            "const": "questlog.steam-activity.v2"
          },
          "account_link": {
            "enum": [
              "linked",
              "unlinked"
            ]
          },
          "permission": {
            "enum": [
              "permitted",
              "denied",
              "privacy_limited",
              "unknown"
            ]
          },
          "availability": {
            "enum": [
              "available",
              "unavailable"
            ]
          },
          "activity": {
            "enum": [
              "playing",
              "unknown"
            ]
          },
          "game": {
            "oneOf": [
              {
                "$ref": "#/components/schemas/Game"
              },
              {
                "type": "null"
              }
            ]
          },
          "reason": {
            "enum": [
              "unknown",
              "visible_active_game",
              "profile_visibility_limited",
              "no_visible_active_game",
              "steam_not_linked",
              "playing_status_disabled",
              "linked_identity_unavailable",
              "steam_service_unconfigured",
              "steam_player_unavailable",
              "owner_rate_limited",
              "steam_timeout",
              "steam_upstream_error",
              "steam_rate_limited",
              "steam_invalid_response",
              "activity_busy",
              "activity_storage_unavailable",
              "refresh_unavailable"
            ]
          },
          "observed_at": {
            "type": [
              "string",
              "null"
            ],
            "format": "date-time",
            "pattern": "Z$"
          },
          "age_seconds": {
            "type": [
              "integer",
              "null"
            ],
            "minimum": 0
          },
          "freshness": {
            "enum": [
              "fresh",
              "stale",
              "unknown"
            ]
          },
          "checked_at": {
            "type": "string",
            "format": "date-time",
            "pattern": "Z$"
          },
          "minimum_poll_interval_seconds": {
            "const": 15
          },
          "retry_after_seconds": {
            "type": "integer",
            "minimum": 1,
            "maximum": 60,
            "description": "Healthy value 15 is the request-start cadence hint, not an extra response-relative sleep. On 429/503, honor HTTP Retry-After from receipt and clear stale/unavailable state."
          }
        },
        "required": [
          "schema",
          "account_link",
          "permission",
          "availability",
          "activity",
          "game",
          "reason",
          "observed_at",
          "age_seconds",
          "freshness",
          "checked_at",
          "minimum_poll_interval_seconds",
          "retry_after_seconds"
        ],
        "allOf": [
          {
            "if": {
              "properties": {
                "activity": {
                  "const": "playing"
                }
              }
            },
            "then": {
              "properties": {
                "permission": {
                  "const": "permitted"
                },
                "availability": {
                  "const": "available"
                },
                "freshness": {
                  "const": "fresh"
                },
                "game": {
                  "$ref": "#/components/schemas/Game"
                },
                "observed_at": {
                  "type": "string"
                },
                "age_seconds": {
                  "type": "integer",
                  "minimum": 0,
                  "maximum": 59
                }
              }
            }
          },
          {
            "if": {
              "properties": {
                "activity": {
                  "const": "unknown"
                }
              }
            },
            "then": {
              "properties": {
                "game": {
                  "type": "null"
                }
              }
            }
          },
          {
            "if": {
              "anyOf": [
                {
                  "properties": {
                    "permission": {
                      "not": {
                        "const": "permitted"
                      }
                    }
                  }
                },
                {
                  "properties": {
                    "freshness": {
                      "not": {
                        "const": "fresh"
                      }
                    }
                  }
                },
                {
                  "properties": {
                    "availability": {
                      "const": "unavailable"
                    }
                  }
                }
              ]
            },
            "then": {
              "properties": {
                "activity": {
                  "const": "unknown"
                },
                "game": {
                  "type": "null"
                }
              }
            }
          },
          {
            "if": {
              "properties": {
                "freshness": {
                  "const": "fresh"
                }
              }
            },
            "then": {
              "properties": {
                "observed_at": {
                  "type": "string"
                },
                "age_seconds": {
                  "type": "integer",
                  "minimum": 0,
                  "maximum": 59
                }
              }
            }
          },
          {
            "if": {
              "properties": {
                "freshness": {
                  "const": "stale"
                }
              }
            },
            "then": {
              "properties": {
                "observed_at": {
                  "type": "string"
                },
                "age_seconds": {
                  "type": "integer",
                  "minimum": 0,
                  "maximum": 300
                }
              }
            }
          },
          {
            "if": {
              "properties": {
                "freshness": {
                  "const": "unknown"
                }
              }
            },
            "then": {
              "properties": {
                "observed_at": {
                  "type": "null"
                },
                "age_seconds": {
                  "type": "null"
                }
              }
            }
          }
        ]
      },
      "Receipt": {
        "type": "object",
        "additionalProperties": false,
        "properties": {
          "schema": {
            "const": "questlog.alfador-ai.steam-activity.v1"
          },
          "iss": {
            "const": "https://questlog.casual-heroes.com"
          },
          "aud": {
            "const": "alfador.core.ai.v1"
          },
          "client_id": {
            "type": "string",
            "const": "alfador-ai-windows"
          },
          "subject_id": {
            "type": "string",
            "pattern": "^[A-Za-z0-9_-]{22,128}$"
          },
          "grant_id": {
            "type": "string",
            "pattern": "^[A-Za-z0-9_-]{22,128}$"
          },
          "device_id": {
            "type": "string",
            "pattern": "^[A-Za-z0-9._:-]{1,128}$"
          },
          "consent_version": {
            "const": "alfador-ai-connect-v2"
          },
          "issued_at": {
            "type": "integer",
            "minimum": 0
          },
          "expires_at": {
            "type": "integer",
            "minimum": 0
          },
          "scopes": {
            "type": "array",
            "uniqueItems": true,
            "minItems": 2,
            "maxItems": 3,
            "items": {
              "enum": [
                "ai:conversation",
                "ai:observations",
                "ai:activity:read"
              ]
            },
            "contains": {
              "const": "ai:conversation"
            },
            "allOf": [
              {
                "contains": {
                  "const": "ai:conversation"
                }
              },
              {
                "contains": {
                  "const": "ai:activity:read"
                }
              }
            ]
          },
          "resources": {
            "type": "array",
            "maxItems": 0
          },
          "authorized": {
            "const": true
          },
          "authorized_at": {
            "type": "integer",
            "minimum": 0
          },
          "activity_fresh_until": {
            "type": [
              "integer",
              "null"
            ],
            "minimum": 0
          },
          "activity": {
            "$ref": "#/components/schemas/Activity"
          },
          "next_poll_after_seconds": {
            "type": "integer",
            "minimum": 15,
            "maximum": 60,
            "description": "Healthy cadence is relative to the Core request-start monotonic timestamp, not response arrival. Error Retry-After is honored from receipt."
          }
        },
        "required": [
          "schema",
          "iss",
          "aud",
          "client_id",
          "subject_id",
          "grant_id",
          "device_id",
          "consent_version",
          "issued_at",
          "expires_at",
          "scopes",
          "resources",
          "authorized",
          "authorized_at",
          "activity_fresh_until",
          "activity",
          "next_poll_after_seconds"
        ],
        "allOf": [
          {
            "if": {
              "properties": {
                "activity": {
                  "properties": {
                    "permission": {
                      "not": {
                        "const": "permitted"
                      }
                    }
                  }
                }
              }
            },
            "then": {
              "properties": {
                "activity_fresh_until": {
                  "type": "null"
                }
              }
            }
          },
          {
            "if": {
              "properties": {
                "activity": {
                  "properties": {
                    "freshness": {
                      "not": {
                        "const": "fresh"
                      }
                    }
                  }
                }
              }
            },
            "then": {
              "properties": {
                "activity_fresh_until": {
                  "type": "null"
                }
              }
            }
          },
          {
            "if": {
              "properties": {
                "activity": {
                  "properties": {
                    "availability": {
                      "const": "unavailable"
                    }
                  }
                }
              }
            },
            "then": {
              "properties": {
                "activity_fresh_until": {
                  "type": "null"
                }
              }
            }
          }
        ]
      },
      "CoreConnectionReceiptV2": {
        "type": "object",
        "additionalProperties": false,
        "properties": {
          "schema": {
            "const": "alfador.ai-connection-receipt.v2"
          },
          "connection_id": {
            "type": "string",
            "pattern": "^[0-9a-f]{32}$"
          },
          "authorization": {
            "const": "server_a_verified"
          },
          "expires_at": {
            "type": "integer",
            "minimum": 0
          },
          "capabilities": {
            "type": "object",
            "additionalProperties": false,
            "properties": {
              "conversation": {
                "const": true
              },
              "local_observations": {
                "type": "boolean"
              },
              "selected_questlog_research": {
                "const": false
              },
              "steam_activity_read": {
                "type": "boolean"
              }
            },
            "required": [
              "conversation",
              "local_observations",
              "selected_questlog_research",
              "steam_activity_read"
            ]
          },
          "tracker_credentials_used": {
            "const": false
          }
        },
        "required": [
          "schema",
          "connection_id",
          "authorization",
          "expires_at",
          "capabilities",
          "tracker_credentials_used"
        ]
      },
      "Error": {
        "type": "object",
        "additionalProperties": false,
        "properties": {
          "error": {
            "enum": [
              "invalid_request",
              "invalid_token",
              "insufficient_scope",
              "activity_not_enabled",
              "workload_authentication_required",
              "request_too_large",
              "unsupported_media_type",
              "rate_limited",
              "service_unavailable"
            ]
          },
          "request_id": {
            "type": "string",
            "pattern": "^[A-Za-z0-9_-]{22,128}$"
          }
        },
        "required": [
          "error",
          "request_id"
        ]
      }
    }
  }
}''')
