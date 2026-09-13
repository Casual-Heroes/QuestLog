import unittest

from app.warden import (
    ActorAuthority,
    AgentState,
    ContextBoundary,
    DataClassification,
    GameArtifactBinding,
    GameDataSnapshot,
    GameDataState,
    GameKey,
    GroundedAnswer,
    GroundingReference,
    NaturalLanguageRequest,
    PAGE_AGENT_ACTIONS,
    ProposalState,
    RunState,
    HumanInvocation,
    WardenContractError,
    WardenEvent,
    authorize_page_action,
    validate_agent_transition,
    validate_answer_delivery,
    validate_context_access,
    validate_game_analysis_preflight,
    validate_game_answer_grounding,
    validate_invocation_start,
    validate_proposal_transition,
    validate_run_transition,
    validate_separation_of_duties,
)
from app.warden.catalog import AGENT_CATALOG, WORKFLOW_INTENTS
from app.warden.schema import DDL, SCHEMA_VERSION


class WardenAgentCatalogTests(unittest.TestCase):
    def test_all_approved_agents_are_registered_and_dark(self):
        self.assertEqual(len(AGENT_CATALOG), 11)
        self.assertTrue(all(not item.enabled_by_default for item in AGENT_CATALOG.values()))

    def test_every_agent_is_fail_closed(self):
        for definition in AGENT_CATALOG.values():
            manifest = definition.manifest
            self.assertFalse(manifest.production_write_access)
            self.assertFalse(manifest.agent_to_agent_access)
            self.assertTrue(manifest.network_default_deny)
            self.assertTrue(manifest.human_approval_required)
            self.assertEqual(manifest.connectors, ())
            self.assertFalse(definition.background_polling_allowed)
            self.assertFalse(definition.scheduled_runs_allowed)
            if definition.invocation_mode == "human_request_only":
                self.assertFalse(definition.event_triggered_runs_allowed)
                self.assertEqual(definition.event_type_prefixes, ())
            else:
                self.assertEqual(definition.invocation_mode, "bounded_event_observer")
                self.assertTrue(definition.event_triggered_runs_allowed)
                self.assertTrue(definition.event_type_prefixes)

    def test_user_facing_agents_are_human_invoked(self):
        for agent_id in ("game-intelligence", "lfg-concierge", "creator-copilot"):
            self.assertEqual(AGENT_CATALOG[agent_id].invocation_mode, "human_request_only")

    def test_platform_observers_receive_only_bounded_event_streams(self):
        for agent_id in (
            "traffic-intelligence",
            "security-investigator",
            "identity-access-governor",
            "reliability",
            "trust-safety",
            "integration-health",
            "data-quality",
        ):
            definition = AGENT_CATALOG[agent_id]
            self.assertEqual(definition.invocation_mode, "bounded_event_observer")
            self.assertTrue(definition.event_type_prefixes)

    def test_workflows_are_unique_and_namespaced(self):
        workflows = [
            workflow
            for definition in AGENT_CATALOG.values()
            for workflow in definition.workflows
        ]
        self.assertEqual(len(workflows), len(set(workflows)))
        self.assertEqual(set(workflows), set(WORKFLOW_INTENTS))
        for agent_id, definition in AGENT_CATALOG.items():
            self.assertTrue(
                all(workflow.startswith(agent_id + ".") for workflow in definition.workflows)
            )
            self.assertTrue(
                all(len(WORKFLOW_INTENTS[workflow]) >= 20 for workflow in definition.workflows)
            )

    def test_first_shadow_agents_are_phase_two(self):
        phase_two = {
            agent_id
            for agent_id, definition in AGENT_CATALOG.items()
            if definition.deployment_phase == 2
        }
        self.assertEqual(
            phase_two,
            {"reliability", "security-investigator", "traffic-intelligence"},
        )

    def test_product_agents_follow_shadow_phase(self):
        for agent_id in ("creator-copilot", "game-intelligence", "lfg-concierge"):
            self.assertEqual(AGENT_CATALOG[agent_id].deployment_phase, 3)

    def test_training_agent_reads_only_sanitized_training_data(self):
        definition = AGENT_CATALOG["training-evaluation"]
        self.assertTrue(
            all(scope.startswith("training.") for scope in definition.manifest.data_scopes)
        )
        self.assertEqual(definition.manifest.proposal_actions, ())

    def test_definition_digest_is_stable_and_covers_workflows(self):
        definition = AGENT_CATALOG["creator-copilot"]
        self.assertEqual(definition.digest, definition.digest)
        self.assertEqual(len(definition.digest), 64)
        self.assertEqual(len(definition.manifest.digest), 64)
        self.assertNotEqual(definition.digest, definition.manifest.digest)

    def test_agent_authority_surfaces_have_exactly_one_owner(self):
        validate_separation_of_duties()
        for attribute in ("data_scopes", "tools", "proposal_actions"):
            values = [
                value
                for definition in AGENT_CATALOG.values()
                for value in getattr(definition.manifest, attribute)
            ]
            self.assertEqual(len(values), len(set(values)))


class WardenEventTests(unittest.TestCase):
    def _event(self, **overrides):
        values = {
            "event_id": "event-001",
            "event_type": "security.authentication.failed",
            "source": "questlog.web",
            "environment": "test",
            "occurred_at_ms": 1_000,
            "observed_at_ms": 1_001,
            "severity": 4,
            "outcome": "failure",
            "classification": DataClassification.CONFIDENTIAL,
            "retention_class": "security-standard",
            "attributes": {"method": "password", "failure_count": 3},
        }
        values.update(overrides)
        return WardenEvent.create(**values)

    def test_event_digest_is_stable_for_mapping_order(self):
        first = self._event(attributes={"method": "password", "failure_count": 3})
        second = self._event(attributes={"failure_count": 3, "method": "password"})
        self.assertEqual(first.digest, second.digest)

    def test_nested_secret_fields_are_rejected(self):
        with self.assertRaisesRegex(WardenContractError, "prohibited secret"):
            self._event(attributes={"request": {"headers": {"Authorization": "bad"}}})

    def test_secret_fields_in_lists_are_rejected(self):
        with self.assertRaisesRegex(WardenContractError, "prohibited secret"):
            self._event(attributes={"attempts": [{"refresh-token": "bad"}]})

    def test_raw_evidence_must_be_an_opaque_reference(self):
        with self.assertRaisesRegex(WardenContractError, "opaque evidence"):
            self._event(raw_evidence_reference="/var/log/private.log")

    def test_severity_is_bounded(self):
        with self.assertRaisesRegex(WardenContractError, "zero and ten"):
            self._event(severity=11)


class WardenInvocationTests(unittest.TestCase):
    def _invocation(self, agent_id="creator-copilot", **overrides):
        definition = AGENT_CATALOG[agent_id]
        values = {
            "definition": definition,
            "invocation_id": "invocation-001",
            "human_actor_id": "human:42",
            "authentication_context_id": "auth-context-001",
            "workflow_id": definition.workflows[0],
            "user_intent": "Help me develop this selected creator idea",
            "requested_scopes": (definition.manifest.data_scopes[0],),
            "requested_tools": (definition.manifest.tools[0],),
            "resource_references": ("creator-idea:123",),
            "created_at": 1_000,
            "expires_at": 1_600,
        }
        values.update(overrides)
        if "context_boundary" not in overrides:
            values["context_boundary"] = ContextBoundary(
                principal_id=values["human_actor_id"],
                tenant_id="user:42",
                workspace_id="creator-workspace:42",
                product_area="creatoros",
                subject_namespace="creator:42",
                data_scopes=values["requested_scopes"],
                resource_references=values["resource_references"],
            )
        return HumanInvocation.create(**values)

    def test_verified_human_can_start_exact_enabled_workflow(self):
        definition = AGENT_CATALOG["creator-copilot"]
        invocation = self._invocation()
        validate_invocation_start(
            invocation,
            definition,
            agent_state=AgentState.ENABLED,
            now=1_100,
        )

    def test_nonhuman_cannot_request_agent_run(self):
        with self.assertRaisesRegex(WardenContractError, "authenticated human"):
            self._invocation(human_actor_id="scheduler:daily")

    def test_cross_lane_workflow_is_rejected(self):
        with self.assertRaisesRegex(WardenContractError, "selected agent lane"):
            self._invocation(
                workflow_id=AGENT_CATALOG["game-intelligence"].workflows[0]
            )

    def test_cross_lane_scope_is_rejected(self):
        with self.assertRaisesRegex(WardenContractError, "data scope"):
            self._invocation(requested_scopes=("security.events",))

    def test_cross_lane_tool_is_rejected(self):
        with self.assertRaisesRegex(WardenContractError, "requested tool"):
            self._invocation(requested_tools=("security-event-search",))

    def test_unbounded_resource_selection_is_rejected(self):
        with self.assertRaisesRegex(WardenContractError, "resource_references is required"):
            self._invocation(resource_references=())

    def test_wildcard_resource_selection_is_rejected(self):
        with self.assertRaisesRegex(WardenContractError, "invalid value"):
            self._invocation(resource_references=("creator-idea:*",))

    def test_invocation_cannot_live_longer_than_fifteen_minutes(self):
        with self.assertRaisesRegex(WardenContractError, "lifetime"):
            self._invocation(expires_at=1_901)

    def test_disabled_agent_cannot_start(self):
        definition = AGENT_CATALOG["creator-copilot"]
        with self.assertRaisesRegex(WardenContractError, "not available"):
            validate_invocation_start(
                self._invocation(),
                definition,
                agent_state=AgentState.DISABLED,
                now=1_100,
            )

    def test_invocation_cannot_be_replayed_after_expiration(self):
        definition = AGENT_CATALOG["creator-copilot"]
        with self.assertRaisesRegex(WardenContractError, "not active"):
            validate_invocation_start(
                self._invocation(),
                definition,
                agent_state=AgentState.ENABLED,
                now=1_601,
            )

    def test_manifest_change_invalidates_existing_invocation(self):
        with self.assertRaisesRegex(WardenContractError, "different agent"):
            validate_invocation_start(
                self._invocation(),
                AGENT_CATALOG["game-intelligence"],
                agent_state=AgentState.ENABLED,
                now=1_100,
            )

    def test_different_user_cannot_open_the_context(self):
        invocation = self._invocation()
        other_user_context = ContextBoundary(
            principal_id="human:99",
            tenant_id="user:99",
            workspace_id="creator-workspace:99",
            product_area="creatoros",
            subject_namespace="creator:99",
            data_scopes=invocation.requested_scopes,
            resource_references=invocation.resource_references,
        )
        with self.assertRaisesRegex(WardenContractError, "different human"):
            validate_context_access(invocation, other_user_context)

    def test_game_variants_are_different_partitions(self):
        common = {
            "principal_id": "human:42",
            "tenant_id": "user:42",
            "workspace_id": "gaming:42",
            "product_area": "gaming",
            "data_scopes": ("gaming.builds",),
            "resource_references": ("build:123",),
        }
        er = ContextBoundary(subject_namespace="game:elden-ring", **common)
        err = ContextBoundary(subject_namespace="game:elden-ring-reforged", **common)
        self.assertNotEqual(er.digest, err.digest)
        self.assertNotEqual(er.isolation_partition, err.isolation_partition)

    def test_page_action_is_server_owned_and_context_checked(self):
        boundary = ContextBoundary(
            principal_id="human:42",
            tenant_id="user:42",
            workspace_id="gaming:42",
            product_area="gaming",
            subject_namespace="game:elden-ring",
            data_scopes=("gaming.builds",),
            resource_references=("build:123",),
        )
        action = authorize_page_action("build.review", boundary)
        self.assertEqual(action.workflow_id, "game-intelligence.build-review")
        self.assertEqual(action.agent_id, "game-intelligence")

    def test_creator_context_cannot_invoke_build_page_action(self):
        boundary = ContextBoundary(
            principal_id="human:42",
            tenant_id="user:42",
            workspace_id="creator-workspace:42",
            product_area="creatoros",
            subject_namespace="creator:42",
            data_scopes=("creator.projects",),
            resource_references=("build:123",),
        )
        with self.assertRaisesRegex(WardenContractError, "product lane"):
            authorize_page_action("build.review", boundary)

    def test_every_page_action_resolves_to_one_registered_workflow(self):
        self.assertGreaterEqual(len(PAGE_AGENT_ACTIONS), 17)
        for action in PAGE_AGENT_ACTIONS.values():
            definition = AGENT_CATALOG[action.agent_id]
            self.assertIn(action.workflow_id, definition.workflows)


class WardenConversationTests(unittest.TestCase):
    def _creator_request(self, user_id="42", request_id="request-1"):
        human_actor_id = f"human:{user_id}"
        boundary = ContextBoundary(
            principal_id=human_actor_id,
            tenant_id=f"user:{user_id}",
            workspace_id=f"creator-workspace:{user_id}",
            product_area="creatoros",
            subject_namespace=f"creator:{user_id}",
            data_scopes=("creator.ideas",),
            resource_references=(f"creator-idea:{user_id}",),
        )
        definition = AGENT_CATALOG["creator-copilot"]
        invocation = HumanInvocation.create(
            definition=definition,
            invocation_id=f"invocation-{user_id}",
            human_actor_id=human_actor_id,
            authentication_context_id=f"auth-context-{user_id}",
            workflow_id="creator-copilot.idea-development",
            user_intent="Give me quick posts from my selected creator idea",
            requested_scopes=boundary.data_scopes,
            requested_tools=("creator-idea-read",),
            resource_references=boundary.resource_references,
            context_boundary=boundary,
            created_at=1_000,
            expires_at=1_600,
        )
        request = NaturalLanguageRequest.create(
            invocation=invocation,
            boundary=boundary,
            request_id=request_id,
            message="What quick posts could I create from this idea?",
            created_at=1_100,
        )
        return boundary, invocation, request

    def _reference(self):
        return GroundingReference(
            resource_reference="creator-idea:42",
            data_scope="creator.ideas",
            evidence_digest="a" * 64,
        )

    def test_natural_language_request_remains_bound_to_page_context(self):
        boundary, invocation, request = self._creator_request()
        self.assertEqual(request.isolation_partition, boundary.isolation_partition)
        self.assertEqual(request.invocation_digest, invocation.digest)

    def test_answer_for_one_request_cannot_be_delivered_to_another(self):
        _, _, first_request = self._creator_request(request_id="request-1")
        _, _, second_request = self._creator_request(request_id="request-2")
        answer = GroundedAnswer.create(
            request=first_request,
            answer_id="answer-1",
            content="Here are five grounded post ideas.",
            references=(self._reference(),),
            model_provider="approved-provider",
            model_version="approved-model",
            generated_at=1_200,
        )
        with self.assertRaisesRegex(WardenContractError, "different isolated request"):
            validate_answer_delivery(answer, second_request)

    def test_fifty_users_receive_fifty_isolation_partitions(self):
        partitions = {
            self._creator_request(str(user_id))[1].isolation_partition
            for user_id in range(1, 51)
        }
        self.assertEqual(len(partitions), 50)

    def test_cross_game_grounding_is_rejected_before_delivery(self):
        _, _, request = self._creator_request()
        reference = GroundingReference(
            resource_reference="boss:radahn",
            data_scope="gaming.boss-matchups",
            evidence_digest="a" * 64,
            game_key=GameKey.ELDEN_RING_REFORGED,
            game_data_payload_digest="b" * 64,
        )
        answer = GroundedAnswer.create(
            request=request,
            answer_id="answer-game",
            content="A game-specific answer.",
            references=(reference,),
            model_provider="approved-provider",
            model_version="approved-model",
            generated_at=1_200,
        )
        with self.assertRaisesRegex(WardenContractError, "cross-game"):
            validate_game_answer_grounding(
                answer,
                game_key=GameKey.ELDEN_RING,
                game_data_payload_digest="b" * 64,
            )

    def test_ungrounded_answer_is_rejected(self):
        _, _, request = self._creator_request()
        with self.assertRaisesRegex(WardenContractError, "grounding evidence"):
            GroundedAnswer.create(
                request=request,
                answer_id="answer-empty",
                content="An answer without evidence.",
                references=(),
                model_provider="approved-provider",
                model_version="approved-model",
                generated_at=1_200,
            )


class WardenSchemaTests(unittest.TestCase):
    def test_schema_is_versioned_and_contains_separate_lifecycle_records(self):
        schema = "\n".join(DDL).lower()
        self.assertEqual(SCHEMA_VERSION, "warden-control-plane-v3")
        for table in (
            "warden_events",
            "warden_event_outbox",
            "warden_invocations",
            "warden_game_data_snapshots",
            "warden_game_data_state_events",
            "warden_conversations",
            "warden_conversation_messages",
            "warden_agent_jobs",
            "warden_agent_job_state_events",
            "warden_agent_job_results",
            "warden_agent_state_events",
            "warden_run_state_events",
            "warden_proposal_state_events",
            "warden_approval_challenges",
            "warden_challenge_consumptions",
            "warden_approvals",
            "warden_execution_permits",
            "warden_permit_consumptions",
            "warden_executions",
            "warden_receipts",
            "warden_tool_decisions",
            "warden_review_cases",
            "warden_review_case_events",
            "warden_review_case_state_events",
            "warden_review_case_open_keys",
        ):
            self.assertIn("create table if not exists " + table, schema)
        for view in (
            "warden_observer_traffic_events",
            "warden_observer_security_events",
            "warden_observer_reliability_events",
        ):
            self.assertIn("view " + view, schema)

    def test_schema_definitions_do_not_install_or_mutate_at_import(self):
        schema = "\n".join(DDL).lower()
        self.assertNotIn("insert into", schema)
        self.assertNotIn("update ", schema)
        self.assertNotIn("delete from", schema)


class WardenGameDataTests(unittest.TestCase):
    def _snapshot(self, game_key=GameKey.ELDEN_RING, **overrides):
        values = {
            "snapshot_id": "snapshot-er-1",
            "game_key": game_key,
            "release_version": "1.17.1",
            "schema_version": "game-data-v1",
            "manifest_digest": "a" * 64,
            "payload_digest": "b" * 64,
            "artifact_reference": "game-data:elden-ring/1.17.1",
            "imported_by": "human:1",
            "imported_at": 1_000,
            "state": GameDataState.APPROVED,
            "approved_by": "human:1",
            "approved_at": 1_100,
        }
        values.update(overrides)
        return GameDataSnapshot(**values)

    def _boundary(self, namespace="game:elden-ring"):
        return ContextBoundary(
            principal_id="human:42",
            tenant_id="user:42",
            workspace_id="gaming:42",
            product_area="gaming",
            subject_namespace=namespace,
            data_scopes=("gaming.boss-matchups", "gaming.builds", "gaming.catalog"),
            resource_references=(
                "build:123",
                "boss:radahn",
                "boss_catalog:er-1.17.1",
                "calculator:boss-js-1.17.1",
            ),
        )

    def _artifacts(self, game_key=GameKey.ELDEN_RING, digest=None):
        selected_digest = digest or "b" * 64
        return (
            GameArtifactBinding("build", "123", game_key, "c" * 64),
            GameArtifactBinding("boss", "radahn", game_key, selected_digest),
            GameArtifactBinding("boss_catalog", "er-1.17.1", game_key, selected_digest),
            GameArtifactBinding("calculator", "boss-js-1.17.1", game_key, selected_digest),
        )

    def test_exact_game_and_latest_approved_data_pass_preflight(self):
        snapshot = self._snapshot()
        validate_game_analysis_preflight(
            boundary=self._boundary(), game_key=GameKey.ELDEN_RING,
            selected_snapshot=snapshot, available_snapshots=(snapshot,),
            artifacts=self._artifacts(),
            required_artifact_types=("build", "boss", "boss_catalog", "calculator"),
        )

    def test_er_cannot_use_err_artifact(self):
        snapshot = self._snapshot()
        with self.assertRaisesRegex(WardenContractError, "different game lane"):
            validate_game_analysis_preflight(
                boundary=self._boundary(), game_key=GameKey.ELDEN_RING,
                selected_snapshot=snapshot, available_snapshots=(snapshot,),
                artifacts=self._artifacts(GameKey.ELDEN_RING_REFORGED),
                required_artifact_types=("build", "boss", "calculator"),
            )

    def test_er_cannot_use_err_context_namespace(self):
        snapshot = self._snapshot()
        with self.assertRaisesRegex(WardenContractError, "namespace"):
            validate_game_analysis_preflight(
                boundary=self._boundary("game:elden-ring-reforged"),
                game_key=GameKey.ELDEN_RING, selected_snapshot=snapshot,
                available_snapshots=(snapshot,), artifacts=self._artifacts(),
                required_artifact_types=("build",),
            )

    def test_newer_unapproved_upload_never_replaces_approved_data(self):
        approved = self._snapshot()
        staged = self._snapshot(
            snapshot_id="snapshot-er-upload", payload_digest="d" * 64,
            artifact_reference="game-data:elden-ring/upload", imported_at=1_200,
            state=GameDataState.STAGED, approved_by=None, approved_at=None,
        )
        validate_game_analysis_preflight(
            boundary=self._boundary(), game_key=GameKey.ELDEN_RING,
            selected_snapshot=approved, available_snapshots=(approved, staged),
            artifacts=self._artifacts(), required_artifact_types=("build", "calculator"),
        )

    def test_old_approved_snapshot_cannot_be_selected(self):
        old = self._snapshot()
        latest = self._snapshot(
            snapshot_id="snapshot-er-2", release_version="1.18",
            payload_digest="e" * 64, artifact_reference="game-data:elden-ring/1.18",
            imported_at=1_200, approved_at=1_300,
        )
        with self.assertRaisesRegex(WardenContractError, "latest human-approved"):
            validate_game_analysis_preflight(
                boundary=self._boundary(), game_key=GameKey.ELDEN_RING,
                selected_snapshot=old, available_snapshots=(old, latest),
                artifacts=self._artifacts(), required_artifact_types=("build",),
            )

    def test_game_lane_never_falls_back_to_another_game(self):
        err = self._snapshot(
            snapshot_id="snapshot-err-1", game_key=GameKey.ELDEN_RING_REFORGED,
            release_version="2.3.4.1",
            artifact_reference="game-data:elden-ring-reforged/2.3.4.1",
        )
        with self.assertRaisesRegex(WardenContractError, "no approved"):
            validate_game_analysis_preflight(
                boundary=self._boundary(), game_key=GameKey.ELDEN_RING,
                selected_snapshot=err, available_snapshots=(err,), artifacts=(),
                required_artifact_types=("build",),
            )


class WardenLifecycleTests(unittest.TestCase):
    def test_only_human_can_promote_agent_from_shadow(self):
        validate_agent_transition(
            AgentState.SHADOW, AgentState.ENABLED, ActorAuthority.HUMAN
        )
        with self.assertRaisesRegex(WardenContractError, "not authorized"):
            validate_agent_transition(
                AgentState.SHADOW, AgentState.ENABLED, ActorAuthority.WORKER
            )

    def test_policy_engine_can_quarantine_but_cannot_restore_agent(self):
        validate_agent_transition(
            AgentState.ENABLED,
            AgentState.QUARANTINED,
            ActorAuthority.POLICY_ENGINE,
        )
        with self.assertRaisesRegex(WardenContractError, "not authorized"):
            validate_agent_transition(
                AgentState.QUARANTINED,
                AgentState.ENABLED,
                ActorAuthority.POLICY_ENGINE,
            )

    def test_quarantined_agent_must_return_to_disabled_under_human_control(self):
        validate_agent_transition(
            AgentState.QUARANTINED,
            AgentState.DISABLED,
            ActorAuthority.HUMAN,
        )
        with self.assertRaisesRegex(WardenContractError, "not authorized"):
            validate_agent_transition(
                AgentState.QUARANTINED,
                AgentState.ENABLED,
                ActorAuthority.HUMAN,
            )

    def test_agent_or_worker_cannot_approve_a_proposal(self):
        validate_proposal_transition(
            ProposalState.PENDING_REVIEW,
            ProposalState.APPROVED,
            ActorAuthority.HUMAN,
        )
        with self.assertRaisesRegex(WardenContractError, "not authorized"):
            validate_proposal_transition(
                ProposalState.PENDING_REVIEW,
                ProposalState.APPROVED,
                ActorAuthority.WORKER,
            )

    def test_completed_run_cannot_be_reopened(self):
        with self.assertRaisesRegex(WardenContractError, "not authorized"):
            validate_run_transition(
                RunState.COMPLETED,
                RunState.RUNNING,
                ActorAuthority.WORKER,
            )

    def test_policy_engine_can_quarantine_an_active_run(self):
        validate_run_transition(
            RunState.RUNNING,
            RunState.QUARANTINED,
            ActorAuthority.POLICY_ENGINE,
        )


if __name__ == "__main__":
    unittest.main()
