"""Server-owned page actions that may request a Warden workflow."""

from __future__ import annotations

from dataclasses import dataclass

from .catalog import AGENT_CATALOG
from .context import ContextBoundary
from .contracts import WardenContractError


@dataclass(frozen=True)
class PageAgentAction:
    action_id: str
    surface: str
    button_label: str
    agent_id: str
    workflow_id: str
    product_area: str
    subject_namespace_prefix: str
    required_resource_types: tuple[str, ...]

    def __post_init__(self) -> None:
        definition = AGENT_CATALOG.get(self.agent_id)
        if definition is None or self.workflow_id not in definition.workflows:
            raise WardenContractError("page action references an unregistered workflow")
        if not self.button_label.strip() or not self.required_resource_types:
            raise WardenContractError("page action needs a label and bounded resources")


def _action(action_id, surface, label, agent_id, workflow_id, product_area,
            namespace_prefix, resource_types):
    return PageAgentAction(
        action_id, surface, label, agent_id, workflow_id, product_area,
        namespace_prefix, tuple(resource_types),
    )


PAGE_AGENT_ACTIONS = {
    item.action_id: item
    for item in (
        _action("boss-matchup.review", "boss-matchup", "Ask about this matchup", "game-intelligence", "game-intelligence.boss-matchup", "gaming", "game:", ("boss", "calculator")),
        _action("build.review", "build-detail", "Review this build", "game-intelligence", "game-intelligence.build-review", "gaming", "game:", ("build",)),
        _action("session.review", "gameplay-session", "Review this session", "game-intelligence", "game-intelligence.session-review", "gaming", "game:", ("session",)),
        _action("lfg.find", "lfg-browse", "Help me find a group", "lfg-concierge", "lfg-concierge.group-search", "lfg", "game:", ("lfg-preferences",)),
        _action("lfg.compatibility", "lfg-detail", "Check group fit", "lfg-concierge", "lfg-concierge.compatibility-review", "lfg", "game:", ("lfg-group", "lfg-preferences")),
        _action("creator.rhythm", "creatoros-rhythm", "Help set my rhythm", "creator-copilot", "creator-copilot.operating-rhythm", "creatoros", "creator:", ("creator-workspace",)),
        _action("creator.week-plan", "creatoros-calendar", "Help plan my week", "creator-copilot", "creator-copilot.week-plan", "creatoros", "creator:", ("creator-workspace", "calendar-window")),
        _action("creator.idea", "creatoros-ideas", "Develop selected ideas", "creator-copilot", "creator-copilot.idea-development", "creatoros", "creator:", ("creator-context",)),
        _action("creator.workbench", "creatoros-workbench", "Build from selected materials", "creator-copilot", "creator-copilot.content-workbench", "creatoros", "creator:", ("creator-material",)),
        _action("creator.review", "creatoros-review", "Review this creator week", "creator-copilot", "creator-copilot.weekly-review", "creatoros", "creator:", ("calendar-window",)),
        _action("platform.traffic", "warden-traffic", "Analyze selected traffic", "traffic-intelligence", "traffic-intelligence.daily-summary", "platform", "platform:traffic", ("metric-window",)),
        _action("platform.security", "warden-security", "Investigate selected events", "security-investigator", "security-investigator.security-case", "platform", "platform:security", ("security-case",)),
        _action("platform.reliability", "warden-reliability", "Analyze selected failures", "reliability", "reliability.error-regression", "platform", "platform:reliability", ("incident",)),
        _action("platform.access", "warden-access", "Review selected access", "identity-access-governor", "identity-access-governor.access-certification", "platform", "platform:identity", ("access-review",)),
        _action("platform.trust", "warden-trust", "Review selected report", "trust-safety", "trust-safety.abuse-report", "platform", "platform:trust", ("abuse-report",)),
        _action("platform.integration", "warden-integrations", "Analyze selected integration", "integration-health", "integration-health.sync-failure", "platform", "platform:integrations", ("integration",)),
        _action("platform.data-quality", "warden-data-quality", "Review selected records", "data-quality", "data-quality.schema-review", "platform", "platform:data-quality", ("record-set",)),
    )
}


def authorize_page_action(action_id: str, boundary: ContextBoundary) -> PageAgentAction:
    try:
        action = PAGE_AGENT_ACTIONS[action_id]
    except KeyError as error:
        raise WardenContractError("page action is not registered") from error
    if boundary.product_area != action.product_area:
        raise WardenContractError("page action is outside the product lane")
    if not boundary.subject_namespace.startswith(action.subject_namespace_prefix):
        raise WardenContractError("page action is outside the subject namespace")
    resource_types = {reference.split(":", 1)[0] for reference in boundary.resource_references}
    if not set(action.required_resource_types).issubset(resource_types):
        raise WardenContractError("page action is missing required bounded resources")
    return action
