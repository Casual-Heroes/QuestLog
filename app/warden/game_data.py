"""Fail-closed game-data release contracts for Game Intelligence."""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum

from .context import ContextBoundary
from .contracts import WardenContractError
from sqlalchemy import text


_SHA256 = re.compile(r"^[a-f0-9]{64}$")


class GameKey(str, Enum):
    ELDEN_RING = "elden_ring"
    ELDEN_RING_REFORGED = "elden_ring_reforged"
    MORTAL_SHELL_2 = "mortal_shell_2"
    NO_REST_FOR_THE_WICKED = "no_rest_for_the_wicked"
    REMNANT_2 = "remnant_2"


GAME_SUBJECT_NAMESPACES = {
    GameKey.ELDEN_RING: "game:elden-ring",
    GameKey.ELDEN_RING_REFORGED: "game:elden-ring-reforged",
    GameKey.MORTAL_SHELL_2: "game:mortal-shell-2",
    GameKey.NO_REST_FOR_THE_WICKED: "game:no-rest-for-the-wicked",
    GameKey.REMNANT_2: "game:remnant-2",
}


class GameDataState(str, Enum):
    STAGED = "staged"
    VALIDATED = "validated"
    APPROVED = "approved"
    REJECTED = "rejected"
    RETIRED = "retired"


@dataclass(frozen=True)
class GameDataSnapshot:
    snapshot_id: str
    game_key: GameKey
    release_version: str
    schema_version: str
    manifest_digest: str
    payload_digest: str
    artifact_reference: str
    imported_by: str
    imported_at: int
    state: GameDataState
    approved_by: str | None = None
    approved_at: int | None = None

    def __post_init__(self) -> None:
        for name in (
            "snapshot_id",
            "release_version",
            "schema_version",
            "artifact_reference",
            "imported_by",
        ):
            if not str(getattr(self, name)).strip():
                raise WardenContractError(f"{name} is required")
        if not isinstance(self.game_key, GameKey):
            raise WardenContractError("game_key must be canonical")
        if not _SHA256.fullmatch(self.manifest_digest):
            raise WardenContractError("manifest_digest must be SHA-256")
        if not _SHA256.fullmatch(self.payload_digest):
            raise WardenContractError("payload_digest must be SHA-256")
        if not self.artifact_reference.startswith("game-data:"):
            raise WardenContractError("game data requires an opaque artifact reference")
        if self.imported_at <= 0:
            raise WardenContractError("imported_at must be positive")
        if self.state is GameDataState.APPROVED:
            if not self.approved_by or not self.approved_by.startswith("human:"):
                raise WardenContractError("approved game data requires a human approver")
            if not self.approved_at or self.approved_at < self.imported_at:
                raise WardenContractError("approved_at must follow import")
        elif self.approved_by is not None or self.approved_at is not None:
            raise WardenContractError("unapproved game data cannot carry approval metadata")


@dataclass(frozen=True)
class GameArtifactBinding:
    artifact_type: str
    artifact_id: str
    game_key: GameKey
    snapshot_payload_digest: str | None = None

    def __post_init__(self) -> None:
        if self.artifact_type not in {
            "boss",
            "boss_catalog",
            "build",
            "calculator",
            "session",
        }:
            raise WardenContractError("game artifact type is not approved")
        if not self.artifact_id.strip():
            raise WardenContractError("artifact_id is required")
        if not isinstance(self.game_key, GameKey):
            raise WardenContractError("artifact game_key must be canonical")
        if self.snapshot_payload_digest is not None and not _SHA256.fullmatch(
            self.snapshot_payload_digest
        ):
            raise WardenContractError("artifact snapshot digest is invalid")


def select_latest_approved_snapshot(
    game_key: GameKey,
    snapshots: tuple[GameDataSnapshot, ...],
) -> GameDataSnapshot:
    matching = [
        snapshot
        for snapshot in snapshots
        if snapshot.game_key is game_key and snapshot.state is GameDataState.APPROVED
    ]
    if not matching:
        raise WardenContractError("no approved game-data snapshot exists for this game")
    latest_time = max(snapshot.approved_at or 0 for snapshot in matching)
    latest = [snapshot for snapshot in matching if snapshot.approved_at == latest_time]
    if len(latest) != 1:
        raise WardenContractError("latest approved game-data snapshot is ambiguous")
    return latest[0]


def validate_game_analysis_preflight(
    *,
    boundary: ContextBoundary,
    game_key: GameKey,
    selected_snapshot: GameDataSnapshot,
    available_snapshots: tuple[GameDataSnapshot, ...],
    artifacts: tuple[GameArtifactBinding, ...],
    required_artifact_types: tuple[str, ...],
) -> None:
    expected_namespace = GAME_SUBJECT_NAMESPACES[game_key]
    if boundary.product_area != "gaming":
        raise WardenContractError("game analysis requires the gaming product lane")
    if boundary.subject_namespace != expected_namespace:
        raise WardenContractError("context game namespace does not match the requested game")
    latest = select_latest_approved_snapshot(game_key, available_snapshots)
    if selected_snapshot.snapshot_id != latest.snapshot_id:
        raise WardenContractError("selected snapshot is not the latest human-approved release")
    if selected_snapshot.payload_digest != latest.payload_digest:
        raise WardenContractError("selected snapshot digest does not match the approved release")
    artifact_types = {artifact.artifact_type for artifact in artifacts}
    if not set(required_artifact_types).issubset(artifact_types):
        raise WardenContractError("required game artifacts are missing")
    for artifact in artifacts:
        if artifact.game_key is not game_key:
            raise WardenContractError("game artifact crossed into a different game lane")
        reference = f"{artifact.artifact_type}:{artifact.artifact_id}"
        if reference not in boundary.resource_references:
            raise WardenContractError("game artifact is outside the selected context")
        if artifact.artifact_type in {"boss", "boss_catalog", "calculator"}:
            if artifact.snapshot_payload_digest != latest.payload_digest:
                raise WardenContractError(
                    "calculation artifact does not match the approved game-data release"
                )


def load_game_data_snapshots(connection, game_key: GameKey) -> tuple[GameDataSnapshot, ...]:
    rows = connection.execute(text("""
        SELECT snapshot.*, state.state, state.actor_id AS state_actor,
               state.created_at AS state_created_at
        FROM warden_game_data_snapshots snapshot
        JOIN warden_game_data_state_events state ON state.id=(
          SELECT MAX(latest.id) FROM warden_game_data_state_events latest
          WHERE latest.snapshot_id=snapshot.snapshot_id
        )
        WHERE snapshot.game_key=:game
        ORDER BY snapshot.imported_at,snapshot.id
    """), {"game": game_key.value}).mappings().all()
    snapshots = []
    for row in rows:
        state = GameDataState(str(row["state"]))
        snapshots.append(GameDataSnapshot(
            snapshot_id=row["snapshot_id"], game_key=game_key,
            release_version=row["release_version"],
            schema_version=row["schema_version"],
            manifest_digest=row["manifest_digest"],
            payload_digest=row["payload_digest"],
            artifact_reference=row["artifact_reference"],
            imported_by=row["imported_by"], imported_at=int(row["imported_at"]),
            state=state,
            approved_by=row["state_actor"] if state is GameDataState.APPROVED else None,
            approved_at=int(row["state_created_at"]) if state is GameDataState.APPROVED else None,
        ))
    return tuple(snapshots)
