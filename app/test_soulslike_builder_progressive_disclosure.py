from pathlib import Path

from django.test import SimpleTestCase


BUILDER = (
    Path(__file__).resolve().parent
    / 'questlog_web/templates/questlog_web/soulslike_builder.html'
)


class SoulslikeBuilderProgressiveDisclosureTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.builder = BUILDER.read_text(encoding='utf-8')

    def test_advanced_analysis_is_closed_by_default(self):
        self.assertIn(
            'class="sl-panel sl-summary-wide hidden" id="weapon-rank-panel"',
            self.builder,
        )
        self.assertIn('data-builder-action="open-weapon-analysis"', self.builder)
        self.assertIn('data-builder-action="open-boss-analysis"', self.builder)
        self.assertIn('data-builder-action="close-build-analysis"', self.builder)

    def test_boss_controls_and_cycle_use_separate_disclosure(self):
        self.assertIn(
            'id="weapon-rank-boss-controls" class="order-first hidden ',
            self.builder,
        )
        self.assertIn(
            'id="weapon-rank-cycle-control" class="hidden block"',
            self.builder,
        )
        self.assertIn(
            "cycleControl?.classList.toggle('hidden', nextMode !== 'boss' || !ACTIVE_BOSS_TARGET_KEY)",
            self.builder,
        )
        self.assertIn(
            "const comparisonReady = nextMode === 'compare' || (nextMode === 'boss' && Boolean(ACTIVE_BOSS_TARGET_KEY));",
            self.builder,
        )
        for element_id in (
            'weapon-rank-primary-filters',
            'weapon-rank-secondary-filters',
            'weapon-rank-summary',
            'weapon-rank-results',
            'weapon-rank-footer',
        ):
            self.assertIn(
                f"document.getElementById('{element_id}')?.classList.toggle('hidden', !comparisonReady)",
                self.builder,
            )

    def test_direct_boss_links_open_boss_analysis(self):
        self.assertIn(
            "const initialMode = INITIAL_BOSS_TARGET ? 'boss' : storedBuildAnalysisMode();",
            self.builder,
        )
        self.assertLess(
            self.builder.index('initializeBuildAnalysisDisclosure();'),
            self.builder.index('loadBossTargets(INITIAL_BOSS_TARGET);'),
        )
        self.assertIn(
            "setBuildAnalysisMode('boss', {recalculate:false});",
            self.builder,
        )

    def test_boss_report_cannot_leak_into_general_or_closed_mode(self):
        self.assertIn(
            "if (ACTIVE_BUILD_ANALYSIS_MODE !== 'boss' || !matchup?.boss || !ACTIVE_BOSS_TARGET_KEY)",
            self.builder,
        )

    def test_boss_recommendation_uses_the_same_visible_ranking_scope(self):
        self.assertIn("query.set('scope', weaponGroup);", self.builder)
        self.assertIn(
            'const finderBest = VISIBLE_WEAPON_RECOMMENDATION?.item || null;',
            self.builder,
        )
        self.assertIn(
            'item: rowsMatchingFilters[0]',
            self.builder,
        )
        self.assertNotIn('const finderBest = WEAPON_RANKINGS[0];', self.builder)

    def test_changing_weapon_group_recalculates_the_server_scope(self):
        self.assertGreaterEqual(
            self.builder.count(
                "input.id === 'weapon-rank-compare-slot' || input.id === 'weapon-rank-group'"
            ),
            2,
        )

    def test_shield_role_uses_the_regulation_name_everywhere(self):
        self.assertIn(
            "['melee','ranged','casting','shields'].forEach(role =>",
            self.builder,
        )
        self.assertIn('role_attack_${role}_${index}', self.builder)
        self.assertIn('role_attack_shield_${index}', self.builder)

    def test_disclosure_has_no_inline_event_handlers(self):
        launcher = self.builder.split('id="build-analysis-launcher"', 1)[1].split(
            '<!-- Every weapon ranked', 1
        )[0]
        self.assertNotIn('onclick=', launcher)
