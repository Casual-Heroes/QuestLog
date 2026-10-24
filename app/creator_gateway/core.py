"""Fail-closed contracts for the multi-tenant creator event gateway.

This module is intentionally transport and database agnostic.  Platform
adapters produce :class:`NormalizedStreamEvent` values; the rule engine may
then turn an event into an allowlisted capability request.  It never accepts a
memory address, executable code, or an arbitrary local command.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import StrEnum
import re
import time
import uuid
from typing import Any, Mapping


class CreatorTier(StrEnum):
    COMMUNITY = "COMMUNITY"
    CREATOR_PRO = "CREATOR_PRO"
    AI_AGENT = "AI_AGENT"


class Platform(StrEnum):
    TWITCH = "TWITCH"
    YOUTUBE = "YOUTUBE"
    KICK = "KICK"
    FOURTHWALL = "FOURTHWALL"


class EventType(StrEnum):
    CHAT_COMMAND = "CHAT_COMMAND"
    BITS = "BITS"
    SUBSCRIPTION = "SUBSCRIPTION"
    SUPERCHAT = "SUPERCHAT"
    TIP_PURCHASE = "TIP_PURCHASE"


class SenderRole(StrEnum):
    BROADCASTER = "BROADCASTER"
    MODERATOR = "MODERATOR"
    VIP = "VIP"
    SUBSCRIBER = "SUBSCRIBER"
    VIEWER = "VIEWER"


TIER_FEATURES = {
    CreatorTier.COMMUNITY: frozenset({
        "static_alerts", "manual_triggers", "chat_text_commands",
    }),
    CreatorTier.CREATOR_PRO: frozenset({
        "static_alerts", "manual_triggers", "chat_text_commands",
        "verified_catalog", "multi_canvas", "audio_bus", "brand_theme",
    }),
    CreatorTier.AI_AGENT: frozenset({
        "static_alerts", "manual_triggers", "chat_text_commands",
        "verified_catalog", "multi_canvas", "audio_bus", "brand_theme",
        "bounded_agent_proposals", "generative_hud", "energy_aggregator",
        "priority_relay",
    }),
}

_IDENTIFIER_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,160}$")
_COMMAND_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")


class GatewayValidationError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def stable_event_id(platform: Platform | str, provider_event_id: str) -> str:
    """Return the same UUID for every redelivery of a provider event."""
    platform_value = Platform(str(platform).upper()).value
    provider_value = str(provider_event_id or "").strip()
    if not _IDENTIFIER_RE.fullmatch(provider_value):
        raise GatewayValidationError("invalid_provider_event_id", "Provider event ID is invalid.")
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"questlog:{platform_value}:{provider_value}"))


@dataclass(frozen=True)
class NormalizedSender:
    platform_user_id: str
    display_name: str
    avatar_url: str = ""
    role: SenderRole = SenderRole.VIEWER

    def __post_init__(self):
        if not _IDENTIFIER_RE.fullmatch(str(self.platform_user_id or "")):
            raise GatewayValidationError("invalid_sender_id", "Sender ID is invalid.")
        if not str(self.display_name or "").strip():
            raise GatewayValidationError("invalid_sender_name", "Sender name is required.")
        object.__setattr__(self, "display_name", str(self.display_name).strip()[:100])
        object.__setattr__(self, "avatar_url", str(self.avatar_url or "").strip()[:500])
        object.__setattr__(self, "role", SenderRole(self.role))


@dataclass(frozen=True)
class NormalizedPayload:
    raw_message: str | None = None
    command_name: str | None = None
    command_args: tuple[str, ...] = ()
    monetary_value_usd_cents: int | None = None
    native_amount_minor: int | None = None
    native_currency: str | None = None
    provider_event_type: str | None = None

    def __post_init__(self):
        if self.command_name and not _COMMAND_RE.fullmatch(self.command_name):
            raise GatewayValidationError("invalid_command", "Command name is invalid.")
        if len(self.command_args) > 20 or any(len(str(arg)) > 200 for arg in self.command_args):
            raise GatewayValidationError("invalid_command_args", "Command arguments exceed limits.")
        for value in (self.monetary_value_usd_cents, self.native_amount_minor):
            if value is not None and (not isinstance(value, int) or value < 0 or value > 100_000_000):
                raise GatewayValidationError("invalid_monetary_value", "Monetary value is invalid.")
        if self.native_currency and not re.fullmatch(r"[A-Z]{3}", self.native_currency):
            raise GatewayValidationError("invalid_currency", "Currency must be an ISO 4217 code.")


@dataclass(frozen=True)
class NormalizedStreamEvent:
    event_id: str
    provider_event_id: str
    streamer_id: str
    platform: Platform
    event_type: EventType
    sender: NormalizedSender
    payload: NormalizedPayload
    timestamp_epoch_ms: int
    schema_version: int = 1

    def __post_init__(self):
        try:
            uuid.UUID(str(self.event_id))
        except (ValueError, TypeError) as exc:
            raise GatewayValidationError("invalid_event_id", "Event ID must be a UUID.") from exc
        if not _IDENTIFIER_RE.fullmatch(str(self.streamer_id or "")):
            raise GatewayValidationError("invalid_streamer_id", "Streamer ID is invalid.")
        if self.event_id != stable_event_id(self.platform, self.provider_event_id):
            raise GatewayValidationError("unstable_event_id", "Event ID does not match provider evidence.")
        object.__setattr__(self, "platform", Platform(self.platform))
        object.__setattr__(self, "event_type", EventType(self.event_type))
        now_ms = int(time.time() * 1000)
        if self.timestamp_epoch_ms < 0 or self.timestamp_epoch_ms > now_ms + 5 * 60 * 1000:
            raise GatewayValidationError("invalid_timestamp", "Event timestamp is invalid.")

    def as_dict(self) -> dict[str, Any]:
        value = asdict(self)
        value["platform"] = self.platform.value
        value["event_type"] = self.event_type.value
        value["sender"]["role"] = self.sender.role.value
        return value


@dataclass(frozen=True)
class CapabilityRequest:
    """An agent proposal before QuestLink signs an executable ticket."""

    capability_id: str
    parameters: Mapping[str, Any]
    catalog_version: str
    duration_seconds: int
    source_event_id: str

    def __post_init__(self):
        if not _IDENTIFIER_RE.fullmatch(str(self.capability_id or "")):
            raise GatewayValidationError("invalid_capability", "Capability ID is invalid.")
        if not _IDENTIFIER_RE.fullmatch(str(self.catalog_version or "")):
            raise GatewayValidationError("invalid_catalog_version", "Catalog version is invalid.")
        if not isinstance(self.parameters, Mapping):
            raise GatewayValidationError("invalid_parameters", "Capability parameters must be an object.")
        if not 0 <= int(self.duration_seconds) <= 3600:
            raise GatewayValidationError("invalid_duration", "Duration is outside the supported range.")
        try:
            uuid.UUID(str(self.source_event_id))
        except (ValueError, TypeError) as exc:
            raise GatewayValidationError("invalid_source_event", "Source event ID is invalid.") from exc


@dataclass(frozen=True)
class CreatorSafetyPolicy:
    global_cooldown_seconds: int = 60
    per_viewer_cooldown_seconds: int = 60
    max_duration_seconds: int = 60
    minimum_usd_cents: int = 0
    enabled_capabilities: frozenset[str] = field(default_factory=frozenset)
    denied_classes: frozenset[str] = field(default_factory=lambda: frozenset({
        "instant_death", "save_mutation", "process_control", "crash", "arbitrary_code",
    }))

    def __post_init__(self):
        if not 0 <= self.global_cooldown_seconds <= 86400:
            raise GatewayValidationError("invalid_global_cooldown", "Global cooldown is invalid.")
        if not 0 <= self.per_viewer_cooldown_seconds <= 86400:
            raise GatewayValidationError("invalid_viewer_cooldown", "Viewer cooldown is invalid.")
        if not 0 <= self.max_duration_seconds <= 3600:
            raise GatewayValidationError("invalid_max_duration", "Maximum duration is invalid.")


def tier_has_feature(tier: CreatorTier | str, feature: str) -> bool:
    try:
        normalized = CreatorTier(str(tier).upper())
    except ValueError:
        return False
    return str(feature) in TIER_FEATURES[normalized]


def authorize_capability(
    *,
    tier: CreatorTier | str,
    request: CapabilityRequest,
    policy: CreatorSafetyPolicy,
    capability_class: str,
    contribution_usd_cents: int = 0,
) -> None:
    """Perform cloud-side admission; the signed QuestLink ticket remains final authority."""
    if not tier_has_feature(tier, "verified_catalog"):
        raise GatewayValidationError("tier_forbidden", "Creator tier does not allow game capabilities.")
    if request.capability_id not in policy.enabled_capabilities:
        raise GatewayValidationError("capability_disabled", "Capability is not enabled by the creator.")
    if str(capability_class) in policy.denied_classes:
        raise GatewayValidationError("capability_class_denied", "Capability class is denied.")
    if request.duration_seconds > policy.max_duration_seconds:
        raise GatewayValidationError("duration_denied", "Capability duration exceeds the creator limit.")
    if int(contribution_usd_cents) < policy.minimum_usd_cents:
        raise GatewayValidationError("threshold_not_met", "Invocation threshold was not met.")
