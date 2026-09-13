"""Isolated natural-language request and grounded-answer contracts."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

from .context import ContextBoundary
from .contracts import WardenContractError
from .game_data import GameKey
from .invocation import HumanInvocation, validate_context_access


MAXIMUM_USER_MESSAGE_CHARACTERS = 8_000
MAXIMUM_ANSWER_CHARACTERS = 40_000


@dataclass(frozen=True)
class NaturalLanguageRequest:
    request_id: str
    invocation_id: str
    invocation_digest: str
    isolation_partition: str
    human_actor_id: str
    message: str
    created_at: int

    @classmethod
    def create(
        cls,
        *,
        invocation: HumanInvocation,
        boundary: ContextBoundary,
        request_id: str,
        message: str,
        created_at: int,
    ) -> "NaturalLanguageRequest":
        validate_context_access(invocation, boundary)
        return cls(
            request_id=request_id,
            invocation_id=invocation.invocation_id,
            invocation_digest=invocation.digest,
            isolation_partition=invocation.isolation_partition,
            human_actor_id=invocation.human_actor_id,
            message=message,
            created_at=created_at,
        )

    def __post_init__(self) -> None:
        for name in (
            "request_id",
            "invocation_id",
            "invocation_digest",
            "isolation_partition",
            "human_actor_id",
        ):
            if not str(getattr(self, name)).strip():
                raise WardenContractError(f"{name} is required")
        if not self.message.strip():
            raise WardenContractError("message is required")
        if len(self.message) > MAXIMUM_USER_MESSAGE_CHARACTERS:
            raise WardenContractError("message exceeds the maximum length")
        if self.created_at <= 0:
            raise WardenContractError("created_at must be positive")


@dataclass(frozen=True)
class GroundingReference:
    resource_reference: str
    data_scope: str
    evidence_digest: str
    game_key: GameKey | None = None
    game_data_payload_digest: str | None = None

    def __post_init__(self) -> None:
        for name in ("resource_reference", "data_scope", "evidence_digest"):
            if not str(getattr(self, name)).strip():
                raise WardenContractError(f"{name} is required")
        if len(self.evidence_digest) != 64:
            raise WardenContractError("evidence_digest must be SHA-256")
        if self.game_key is not None:
            if not isinstance(self.game_key, GameKey):
                raise WardenContractError("grounding game_key must be canonical")
            if not self.game_data_payload_digest or len(self.game_data_payload_digest) != 64:
                raise WardenContractError("game grounding requires a game-data digest")
        elif self.game_data_payload_digest is not None:
            raise WardenContractError("non-game grounding cannot carry a game-data digest")


@dataclass(frozen=True)
class GroundedAnswer:
    answer_id: str
    request_id: str
    invocation_id: str
    invocation_digest: str
    isolation_partition: str
    content: str
    references: tuple[GroundingReference, ...]
    model_provider: str
    model_version: str
    generated_at: int

    @classmethod
    def create(
        cls,
        *,
        request: NaturalLanguageRequest,
        answer_id: str,
        content: str,
        references: tuple[GroundingReference, ...],
        model_provider: str,
        model_version: str,
        generated_at: int,
    ) -> "GroundedAnswer":
        return cls(
            answer_id=answer_id,
            request_id=request.request_id,
            invocation_id=request.invocation_id,
            invocation_digest=request.invocation_digest,
            isolation_partition=request.isolation_partition,
            content=content,
            references=tuple(references),
            model_provider=model_provider,
            model_version=model_version,
            generated_at=generated_at,
        )

    def __post_init__(self) -> None:
        for name in (
            "answer_id",
            "request_id",
            "invocation_id",
            "invocation_digest",
            "isolation_partition",
            "model_provider",
            "model_version",
        ):
            if not str(getattr(self, name)).strip():
                raise WardenContractError(f"{name} is required")
        if not self.content.strip():
            raise WardenContractError("answer content is required")
        if len(self.content) > MAXIMUM_ANSWER_CHARACTERS:
            raise WardenContractError("answer exceeds the maximum length")
        if not self.references:
            raise WardenContractError("answers must identify their grounding evidence")
        if self.generated_at <= 0:
            raise WardenContractError("generated_at must be positive")

    @property
    def digest(self) -> str:
        reference_values = sorted(
            f"{item.resource_reference}|{item.data_scope}|{item.evidence_digest}|"
            f"{item.game_key.value if item.game_key else ''}|"
            f"{item.game_data_payload_digest or ''}"
            for item in self.references
        )
        payload = "\n".join((
            self.answer_id,
            self.request_id,
            self.invocation_id,
            self.invocation_digest,
            self.isolation_partition,
            self.content,
            *reference_values,
            self.model_provider,
            self.model_version,
            str(self.generated_at),
        ))
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def validate_answer_delivery(
    answer: GroundedAnswer,
    request: NaturalLanguageRequest,
) -> None:
    expected = (
        request.request_id,
        request.invocation_id,
        request.invocation_digest,
        request.isolation_partition,
    )
    actual = (
        answer.request_id,
        answer.invocation_id,
        answer.invocation_digest,
        answer.isolation_partition,
    )
    if actual != expected:
        raise WardenContractError("answer belongs to a different isolated request")


def validate_game_answer_grounding(
    answer: GroundedAnswer,
    *,
    game_key: GameKey,
    game_data_payload_digest: str,
) -> None:
    for reference in answer.references:
        if reference.game_key is not None and reference.game_key is not game_key:
            raise WardenContractError("answer contains cross-game grounding")
        if (
            reference.game_key is not None
            and reference.game_data_payload_digest != game_data_payload_digest
        ):
            raise WardenContractError("answer contains grounding from the wrong game release")
