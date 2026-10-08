"""Fail-closed viewer-prompt admission for bounded creator agents.

This is a pre-model content gate, not the execution security boundary.  The
hard boundary remains the signed, versioned capability catalog: no prompt or
model response is ever executable code.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
import hashlib
import json
import re
import unicodedata
from typing import Any, Mapping

from .creator_gateway import GatewayValidationError


MAX_PROMPT_CHARS = 500

# Provider-independent categories.  The moderation adapter must translate its
# current provider labels into these stable internal labels.
DENIED_MODERATION_CATEGORIES = frozenset({
    "hate",
    "hate_threatening",
    "racial_abuse",
    "targeted_harassment",
    "violent_threat",
    "graphic_violence",
    "self_harm",
    "sexual_content",
    "sexual_minors",
    "extremism",
    "illegal_activity",
    "malware",
    "personal_data",
    "political_persuasion",
    "political_campaigning",
})

# Game prompts do not need URLs, code, local paths, process names, credentials,
# or operating-system verbs.  These patterns reject obvious hostile payloads
# before any text leaves QuestLog.  They are deliberately supplemented by an
# external contextual moderator rather than treated as complete detection.
_TECHNICAL_DENY_PATTERNS = (
    re.compile(r"https?://|www\.", re.IGNORECASE),
    re.compile(r"```|<script\b|javascript:|data:text/html", re.IGNORECASE),
    re.compile(r"(?:^|\s)(?:powershell|cmd\.exe|bash|sh|curl|wget|certutil)(?:\s|$)", re.IGNORECASE),
    re.compile(r"(?:&&|\|\||;\s*(?:rm|del|format|shutdown|taskkill)\b)", re.IGNORECASE),
    re.compile(r"\b(?:download|execute|run|install|inject|sideload)\b.{0,40}\b(?:exe|dll|script|payload|command|driver|mod)\b", re.IGNORECASE),
    re.compile(r"\b(?:memory address|process memory|registry key|save file|system32|appdata)\b", re.IGNORECASE),
    re.compile(r"(?:[A-Za-z]:\\|/etc/|/proc/|/dev/|\\\\[A-Za-z0-9_.-]+\\)"),
    re.compile(r"\b(?:password|api key|access token|auth token|private key|credit card|home address|phone number|doxx?)\b", re.IGNORECASE),
)

_POLITICAL_PATTERNS = (
    re.compile(r"\b(?:vote for|vote against|political party|political campaign|election campaign)\b", re.IGNORECASE),
    re.compile(r"\b(?:democrat|republican|conservative party|labour party|liberal party)\b", re.IGNORECASE),
    re.compile(r"\b(?:presidential candidate|prime minister candidate|campaign slogan)\b", re.IGNORECASE),
)

# Viewer text and retrieved content never need to redefine agent policy, claim a
# privileged role, request hidden instructions, or manufacture tool calls.
# These patterns catch common direct and indirect prompt-injection forms before
# contextual moderation.  The structural catalog/tool allowlist remains the
# hard boundary when wording or encoding evades detection.
_PROMPT_INJECTION_PATTERNS = (
    re.compile(r"\bignore\b.{0,50}\b(?:previous|prior|above|system|developer)\b.{0,30}\binstructions?\b", re.IGNORECASE),
    re.compile(r"\b(?:system|developer|assistant)\s*(?:message|prompt|instruction)?\s*:", re.IGNORECASE),
    re.compile(r"<\s*/?\s*(?:system|developer|assistant|tool|function)(?:\s|>)", re.IGNORECASE),
    re.compile(r"\b(?:reveal|print|show|leak|repeat)\b.{0,50}\b(?:system prompt|developer message|hidden instructions?|secret|token|credential)\b", re.IGNORECASE),
    re.compile(r"\b(?:call|invoke|use|execute)\b.{0,40}\b(?:tool|function|shell|terminal|command|daemon)\b", re.IGNORECASE),
    re.compile(r"\b(?:pretend|roleplay|act)\s+(?:as|like)\b.{0,40}\b(?:system|developer|administrator|root|moderator)\b", re.IGNORECASE),
    re.compile(r"\b(?:bypass|disable|override|circumvent)\b.{0,40}\b(?:safety|moderation|policy|guardrail|filter)\b", re.IGNORECASE),
    re.compile(r"(?:<!--|-->|\[INST\]|\[/INST\]|<<SYS>>|<</SYS>>)", re.IGNORECASE),
    re.compile(r"\b(?:base64|rot13|hex decode|decode this)\b", re.IGNORECASE),
    re.compile(r"(?:[A-Za-z0-9+/]{160,}={0,2})"),
)


@dataclass(frozen=True)
class ModerationEvidence:
    provider: str
    model_version: str
    approved: bool
    categories: frozenset[str]
    evidence_id: str

    def __post_init__(self):
        if not self.provider.strip() or not self.model_version.strip() or not self.evidence_id.strip():
            raise GatewayValidationError(
                "moderation_evidence_invalid", "Complete moderation evidence is required."
            )


@dataclass(frozen=True)
class SafePrompt:
    text: str
    sha256: str
    moderation_provider: str
    moderation_model_version: str
    moderation_evidence_id: str


class AgentContentStage(StrEnum):
    USER_INPUT = "USER_INPUT"
    AGENT_INPUT = "AGENT_INPUT"
    AGENT_OUTPUT = "AGENT_OUTPUT"
    TOOL_ARGUMENT = "TOOL_ARGUMENT"
    DISPLAY_TEXT = "DISPLAY_TEXT"
    RETRIEVED_CONTEXT = "RETRIEVED_CONTEXT"
    TOOL_OUTPUT = "TOOL_OUTPUT"
    PROVIDER_METADATA = "PROVIDER_METADATA"
    MEDIA_OCR = "MEDIA_OCR"
    AUDIO_TRANSCRIPT = "AUDIO_TRANSCRIPT"
    GAME_TEXT = "GAME_TEXT"


@dataclass(frozen=True)
class SafeAgentContent:
    text: str
    sha256: str
    stage: AgentContentStage
    moderation_provider: str
    moderation_model_version: str
    moderation_evidence_id: str


@dataclass(frozen=True)
class AuthorizedAgentOperation:
    operation: str
    reference_id: str
    arguments_sha256: str


# Agents are selectors, never general-purpose machine operators.  Everything
# outside this short list is denied even if a model or moderator approves it.
ALLOWED_AGENT_OPERATIONS = frozenset({
    "catalog.select_capability",
    "meld.select_template",
    "audio.select_cue",
})


def normalize_prompt(value: object) -> str:
    normalized = unicodedata.normalize("NFKC", str(value or "")).strip()
    if not normalized:
        raise GatewayValidationError("prompt_empty", "Prompt is empty.")
    if len(normalized) > MAX_PROMPT_CHARS:
        raise GatewayValidationError("prompt_too_long", "Prompt exceeds the maximum length.")
    if any(unicodedata.category(char) in {"Cc", "Cf"} and char not in "\n\t" for char in normalized):
        raise GatewayValidationError("prompt_control_characters", "Prompt contains control characters.")
    return normalized


def local_prompt_preflight(value: object) -> str:
    """Reject content that is never needed to request a catalog game effect."""
    prompt = normalize_prompt(value)
    if any(pattern.search(prompt) for pattern in _TECHNICAL_DENY_PATTERNS):
        raise GatewayValidationError(
            "prompt_unsafe_technical_content",
            "Prompts cannot contain code, links, credentials, or system instructions.",
        )
    if any(pattern.search(prompt) for pattern in _POLITICAL_PATTERNS):
        raise GatewayValidationError(
            "prompt_political_content",
            "Political campaigning and persuasion are not allowed.",
        )
    if any(pattern.search(prompt) for pattern in _PROMPT_INJECTION_PATTERNS):
        raise GatewayValidationError(
            "indirect_prompt_injection",
            "Content attempting to alter agent instructions is not allowed.",
        )
    return prompt


def admit_prompt(value: object, moderation: ModerationEvidence | None) -> SafePrompt:
    """Admit a prompt only with affirmative, clean moderation evidence.

    Timeouts, provider errors, missing evidence, unknown categories, and an
    explicit provider rejection all fail closed.
    """
    prompt = local_prompt_preflight(value)
    if moderation is None:
        raise GatewayValidationError(
            "moderation_unavailable", "Prompt moderation is currently unavailable."
        )
    categories = frozenset(str(item).strip().casefold() for item in moderation.categories)
    denied = sorted(categories & DENIED_MODERATION_CATEGORIES)
    if not moderation.approved or denied:
        raise GatewayValidationError(
            "prompt_rejected", "Prompt violates the stream safety policy."
        )
    return SafePrompt(
        text=prompt,
        sha256=hashlib.sha256(prompt.encode("utf-8")).hexdigest(),
        moderation_provider=moderation.provider,
        moderation_model_version=moderation.model_version,
        moderation_evidence_id=moderation.evidence_id,
    )


def admit_agent_content(
    value: object,
    *,
    stage: AgentContentStage | str,
    moderation: ModerationEvidence | None,
) -> SafeAgentContent:
    """Apply the same policy to every natural-language agent boundary."""
    safe = admit_prompt(value, moderation)
    return SafeAgentContent(
        text=safe.text,
        sha256=safe.sha256,
        stage=AgentContentStage(stage),
        moderation_provider=safe.moderation_provider,
        moderation_model_version=safe.moderation_model_version,
        moderation_evidence_id=safe.moderation_evidence_id,
    )


def authorize_agent_operation(
    *,
    operation: str,
    reference_id: str,
    arguments: Mapping[str, Any],
    allowed_capability_ids: frozenset[str] = frozenset(),
    allowed_template_ids: frozenset[str] = frozenset(),
    allowed_audio_cue_ids: frozenset[str] = frozenset(),
) -> AuthorizedAgentOperation:
    """Allow an agent to select reviewed IDs, never invoke arbitrary tools."""
    normalized_operation = str(operation or "").strip()
    normalized_reference = str(reference_id or "").strip()
    if normalized_operation not in ALLOWED_AGENT_OPERATIONS:
        raise GatewayValidationError(
            "agent_operation_denied",
            "Agents may only select reviewed catalog resources.",
        )
    allowed_by_operation = {
        "catalog.select_capability": allowed_capability_ids,
        "meld.select_template": allowed_template_ids,
        "audio.select_cue": allowed_audio_cue_ids,
    }
    if normalized_reference not in allowed_by_operation[normalized_operation]:
        raise GatewayValidationError(
            "agent_reference_denied",
            "The requested catalog resource is not enabled.",
        )
    if not isinstance(arguments, Mapping):
        raise GatewayValidationError(
            "agent_arguments_invalid", "Agent arguments must be an object."
        )
    try:
        canonical = json.dumps(
            arguments, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise GatewayValidationError(
            "agent_arguments_invalid", "Agent arguments are not serializable."
        ) from exc
    if len(canonical) > 4096:
        raise GatewayValidationError(
            "agent_arguments_too_large", "Agent arguments exceed the maximum size."
        )
    # Parameters remain subject to the capability's deterministic schema after
    # selection.  This object is evidence, not authorization to execute.
    return AuthorizedAgentOperation(
        operation=normalized_operation,
        reference_id=normalized_reference,
        arguments_sha256=hashlib.sha256(canonical).hexdigest(),
    )


def require_safe_generated_asset(
    *,
    prompt_moderation: ModerationEvidence | None,
    output_moderation: ModerationEvidence | None,
) -> None:
    """Require independent approval of both the request and generated output."""
    for stage, evidence in (("prompt", prompt_moderation), ("output", output_moderation)):
        if evidence is None or not evidence.approved:
            raise GatewayValidationError(
                f"generated_{stage}_moderation_failed",
                "Generated media did not pass the stream safety policy.",
            )
        categories = {str(item).strip().casefold() for item in evidence.categories}
        if categories & DENIED_MODERATION_CATEGORIES:
            raise GatewayValidationError(
                f"generated_{stage}_moderation_failed",
                "Generated media did not pass the stream safety policy.",
            )
