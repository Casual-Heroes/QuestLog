"""Immutable data boundary for one human-requested agent run."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Any

from .contracts import WardenContractError


_BOUNDARY_VALUE = re.compile(r"^[a-z0-9][a-z0-9:._-]{1,159}$")


@dataclass(frozen=True)
class ContextBoundary:
    principal_id: str
    tenant_id: str
    workspace_id: str
    product_area: str
    subject_namespace: str
    data_scopes: tuple[str, ...]
    resource_references: tuple[str, ...]

    def __post_init__(self) -> None:
        if not self.principal_id.startswith("human:"):
            raise WardenContractError("context principal must be an authenticated human")
        for name in (
            "principal_id",
            "tenant_id",
            "workspace_id",
            "product_area",
            "subject_namespace",
        ):
            if not _BOUNDARY_VALUE.fullmatch(str(getattr(self, name))):
                raise WardenContractError(f"{name} is invalid")
        for name, values in (
            ("data_scopes", self.data_scopes),
            ("resource_references", self.resource_references),
        ):
            if not values:
                raise WardenContractError(f"{name} is required")
            if len(values) != len(set(values)):
                raise WardenContractError(f"{name} cannot contain duplicates")
            if any(not _BOUNDARY_VALUE.fullmatch(value) or "*" in value for value in values):
                raise WardenContractError(f"{name} contains an invalid value")

    def canonical_payload(self) -> dict[str, Any]:
        return {
            "data_scopes": sorted(self.data_scopes),
            "principal_id": self.principal_id,
            "product_area": self.product_area,
            "resource_references": sorted(self.resource_references),
            "subject_namespace": self.subject_namespace,
            "tenant_id": self.tenant_id,
            "workspace_id": self.workspace_id,
        }

    @property
    def digest(self) -> str:
        canonical = json.dumps(
            self.canonical_payload(), sort_keys=True, separators=(",", ":"),
            ensure_ascii=False, allow_nan=False,
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    @property
    def isolation_partition(self) -> str:
        boundary = "|".join((
            self.principal_id,
            self.tenant_id,
            self.workspace_id,
            self.product_area,
            self.subject_namespace,
        ))
        return hashlib.sha256(boundary.encode("utf-8")).hexdigest()
