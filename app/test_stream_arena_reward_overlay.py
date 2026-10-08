from pathlib import Path

from django.test import SimpleTestCase

from app.questlog_web.stream_arena import HORROR_ACTION_CATALOG


ROOT = Path(__file__).resolve().parents[1]
ADAPTER = ROOT / "app/questlog_web/static/questlog_web/meld_stream_arena_v1.js"
OVERLAY = ROOT / "app/questlog_web/static/questlog_web/meld_stream_rewards_overlay_v1.html"
TOOLS = ROOT / "app/questlog_web/templates/questlog_web/stream_arena_control.html"
HORROR_BRIDGE = (
    ROOT / "app/questlog_web/static/questlog_web/meld_horror_questlog_bridge_v1.js"
)


class StreamArenaRewardOverlayTests(SimpleTestCase):
    def test_reward_overlay_accepts_bounded_duration_and_orientation(self):
        source = OVERLAY.read_text(encoding="utf-8")
        self.assertIn('params.get("duration") || 10', source)
        self.assertIn("Math.max(4000, Math.min(20000", source)
        self.assertIn('params.get("orientation") || "landscape"', source)
        self.assertIn("pollMs: 350", source)

    def test_adapter_prefers_overlay_duration_and_preserves_art_ratio(self):
        source = ADAPTER.read_text(encoding="utf-8")
        self.assertIn("config.rewardDurationMs ||", source)
        self.assertIn('preserveAspectRatio="xMidYMid meet"', source)
        self.assertIn("ql-orientation-${config.rewardOrientation}", source)
        self.assertIn("ql-portrait-viewport-mismatch", source)
        self.assertIn('stage.className = "ql-reward-stage"', source)
        self.assertIn("min-height:320px", source)
        self.assertIn("font-size:20px", source)

    def test_reward_plaque_uses_production_copy_and_profile_image(self):
        source = ADAPTER.read_text(encoding="utf-8")
        self.assertIn('makeSpan("ql-reward-role", viewerTitle)', source)
        self.assertIn('payload.avatar_url || ""', source)
        self.assertIn('avatar.className = "ql-reward-avatar"', source)
        self.assertIn('crest.textContent = ""', source)
        self.assertIn('object-position:50% 50%', source)
        self.assertNotIn("Hero Invocation`", source)
        self.assertNotIn("The Arena previews", source)
        self.assertNotIn('makeSpan("ql-reward-state"', source)
        self.assertIn('["stream_reward_redeemed", "game_invocation"]', source)
        self.assertIn('action.ability_name || payload.ability_name', source)
        self.assertIn('action.flavor_text || payload.flavor_text', source)
        self.assertIn('action.value_label || payload.value_label', source)

    def test_broadcaster_tools_publish_native_urls_for_both_canvases(self):
        source = TOOLS.read_text(encoding="utf-8")
        self.assertIn("Native fallback · Landscape", source)
        self.assertIn("Native fallback · Portrait", source)
        self.assertIn("orientation=landscape", source)
        self.assertIn("orientation=portrait", source)
        self.assertIn('id="rewards-overlay-duration"', source)
        self.assertIn("top:26%", ADAPTER.read_text(encoding="utf-8"))
        self.assertIn("questlog:reward-overlay-duration:", source)
        self.assertIn("window.localStorage.setItem", source)
        self.assertIn("window.localStorage.getItem", source)
        self.assertIn('id="invocation-presentation-mode"', source)
        self.assertIn('id="save-invocation-presentation"', source)
        self.assertIn("On-the-fly · automatic premade fallback", source)
        self.assertIn("configure_invocation_presentation", source)
        self.assertIn("v=invocation1", source)
        self.assertIn('id="universal-souls-invocation-link"', source)
        self.assertIn("Universal Souls Invocation Engine", source)
        self.assertIn("Production source", source)
        self.assertIn("Keep disabled", source)

    def test_broadcaster_tools_include_full_questlink_self_test(self):
        tools = TOOLS.read_text(encoding="utf-8")
        view = (
            ROOT / "app/questlog_web/views_stream_arena_site.py"
        ).read_text(encoding="utf-8")
        self.assertIn('data-questlink-test="{{ action.capability_id }}"', tools)
        catalog = (
            ROOT / "questlink/contracts/ms2_actions_v1.json"
        ).read_text(encoding="utf-8")
        self.assertIn('"ms2.second_wind"', catalog)
        self.assertIn('"ms2.bottomless_resolve"', catalog)
        self.assertIn('id="questlink-economy-mode"', tools)
        self.assertIn('id="save-questlink-economy"', tools)
        self.assertIn('id="questlink-execution-mode"', tools)
        self.assertIn("Live Mortal Shell II · native-last-stand-1", tools)
        self.assertIn("connection.verified_capabilities", tools)
        self.assertIn("connection.testable_capabilities", tools)
        self.assertNotIn("!advertised", tools)
        self.assertIn("Simulator · no game mutation", tools)
        self.assertIn("Test + Live runs the real action for 0 HP", tools)
        self.assertIn("Test · always 0 HP", tools)
        self.assertIn("Production · charge configured prices", tools)
        self.assertIn("configure_questlink_economy", view)
        self.assertIn('charge_during_testing=economy_mode == "production"', view)
        self.assertIn("required_runtime_mode=execution_mode", view)
        self.assertIn("MORTAL_SHELL_2_PRODUCTION_CAPABILITY_IDS", view)
        self.assertIn("questlink_test_status", tools)
        self.assertIn("result.receipt_error || result.result_code", tools)
        self.assertIn('"receipt_error": receipt_error', view)
        self.assertIn("questlink_connection_status", tools)
        self.assertIn('id="questlink-connection-status"', tools)
        self.assertIn("QuestLink live controls", tools)
        self.assertIn("Execution target mismatch · QuestLink reports runtime", tools)
        self.assertIn("waitForQuestLinkTest(payload.result.ticket_id, capabilityId, 60)", tools)
        self.assertIn("const questlinkTestsInFlight = new Set()", tools)
        self.assertNotIn("questlinkTestButtons.forEach(function (button) { button.disabled = true; })", tools)
        self.assertIn("button.disabled = questlinkSettingsDirty || actionPending || !configured || !questlinkRuntimeReady", tools)
        self.assertIn("action binding' + (advertisedCount === 1 ? '' : 's') + ' advertised'", tools)
        self.assertIn("performance_budget_exceeded", tools)
        self.assertIn("Severed (Dark Form)", tools)
        self.assertIn("Dark Form is connected", tools)
        self.assertIn("Dead requires a normal in-game respawn", tools)
        self.assertIn("FPS safety breaker is latched", tools)
        play = (
            ROOT / "app/questlog_web/templates/questlog_web/stream_arena_play.html"
        ).read_text(encoding="utf-8")
        self.assertIn('data-cooldown-until="{{ power.cooldown_until }}"', play)
        self.assertIn("On cooldown ·", play)
        self.assertIn("function renderPowerCooldown", play)
        self.assertIn("power.runtime_available", play)
        self.assertIn("QuestLink is not advertising this power", play)
        self.assertIn(
            "window.addEventListener('load', refreshQuestlinkConnection",
            tools,
        )
        self.assertNotIn("    refreshQuestlinkConnection();", tools)
        self.assertNotIn('QuestLink self-tests are available only in testing mode.', view)
        self.assertIn("queue_stream_hero_point_ticket", view)

    def test_horror_bridge_covers_every_server_owned_action_and_renderer(self):
        source = HORROR_BRIDGE.read_text(encoding="utf-8")
        self.assertIn('event.type !== "horror_action"', source)
        self.assertIn('payload.status !== "applied"', source)
        self.assertIn('payload.active_mode !== "horror"', source)
        for command, definition in HORROR_ACTION_CATALOG.items():
            with self.subTest(command=command):
                self.assertIn(f'"{command}"', source)
                for renderer in definition["renderer_targets"]:
                    self.assertIn(f'"{renderer}"', source)
        for renderer in (
            "invocations", "curses", "jumpscares", "banner", "relics",
        ):
            self.assertIn(f'renderer === "{renderer}"', source)
    def test_broadcaster_tools_have_bookmarkable_admin_navigation(self):
        tools = TOOLS.read_text(encoding="utf-8")
        self.assertIn('id="arena-admin-nav"', tools)
        self.assertIn('href="#actions/help"', tools)
        self.assertIn('id="questlink-action-search"', tools)
        self.assertIn('data-questlink-filter="help"', tools)
        self.assertIn('data-questlink-filter="hinder"', tools)
        self.assertIn('data-questlink-filter="settings"', tools)
        self.assertIn("function applyAdminRoute(options)", tools)
        self.assertIn("window.addEventListener('hashchange', applyAdminRoute)", tools)
        self.assertIn("window.history.pushState(null, '', '#actions/'", tools)
        self.assertIn("applyAdminRoute({skipScroll: true})", tools)

    def test_viewer_page_has_tabs_and_live_second_wind(self):
        play = (
            ROOT / "app/questlog_web/templates/questlog_web/stream_arena_play.html"
        ).read_text(encoding="utf-8")
        view = (
            ROOT / "app/questlog_web/views_stream_arena_site.py"
        ).read_text(encoding="utf-8")
        self.assertIn('data-viewer-tab="combat"', play)
        self.assertIn('data-viewer-tab="powers"', play)
        self.assertIn('data-viewer-tab="loadout"', play)
        self.assertIn('data-viewer-tab="rewards"', play)
        self.assertIn('data-viewer-tab="account"', play)
        self.assertIn('data-power-action="use"', play)
        self.assertIn("Owned forever", play)
        self.assertIn('data-power-filter="owned"', play)
        self.assertIn("waitForViewerQuestLink", play)
        self.assertIn("def api_stream_arena_questlink", view)
        self.assertIn("queue_stream_hero_point_ticket", view)
        self.assertIn("def stream_arena_play_legacy", view)

    def test_each_platform_uses_its_own_stored_avatar(self):
        view = (
            ROOT / "app/questlog_web/views_stream_arena_site.py"
        ).read_text(encoding="utf-8")
        models = (ROOT / "app/questlog_web/models.py").read_text(encoding="utf-8")
        self.assertIn('"twitch": "twitch_avatar_url"', view)
        self.assertIn('"youtube": "youtube_avatar_url"', view)
        self.assertIn("twitch_avatar_url = Column", models)
        self.assertIn("youtube_avatar_url = Column", models)
