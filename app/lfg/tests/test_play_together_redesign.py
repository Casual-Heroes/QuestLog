from pathlib import Path
import shutil
import subprocess
from types import SimpleNamespace

from django.test import SimpleTestCase
from django.template.loader import render_to_string


class PlayTogetherRedesignTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        app_root = Path(__file__).resolve().parents[2]
        cls.template_roots = (
            app_root / 'lfg' / 'templates' / 'questlog_web',
            app_root / 'communities_social' / 'templates' / 'questlog_web',
            app_root / 'questlog_web' / 'templates' / 'questlog_web',
        )

    def source(self, name):
        path = next(root / name for root in self.template_roots if (root / name).is_file())
        return path.read_text(encoding='utf-8')

    def test_primary_play_together_pages_share_one_local_navigation(self):
        include = "{% include 'questlog_web/partials/play_together_nav.html' %}"
        for name in (
            'lfg_browse.html',
            'lfg_create.html',
            'lfg_detail.html',
            'lfg_calendar.html',
            'lfg_my_groups.html',
            'gamers.html',
        ):
            with self.subTest(template=name):
                self.assertEqual(self.source(name).count(include), 1)

        navigation = self.source('partials/play_together_nav.html')
        for label in ('Groups', 'Players', 'Schedule', 'My Activity'):
            self.assertIn(label, navigation)

        sidebar = self.source('partials/web_sidebar.html')
        self.assertEqual(sidebar.count('<span>Play Together</span>'), 1)
        self.assertNotIn('<span>Find Groups</span>', sidebar)
        self.assertNotIn('<span>LFG Calendar</span>', sidebar)

    def test_group_browser_uses_compact_cards_and_honest_discovery_lanes(self):
        source = self.source('lfg_browse.html')
        self.assertIn('function renderCompactGroup(group)', source)
        self.assertIn('.ql-lfg-card-layout', source)
        self.assertIn('grid-template-columns: 6rem minmax(0, 1fr)', source)
        self.assertIn('grid-template-columns: repeat(2, minmax(0, 1fr))', source)
        self.assertIn('ql-game-art ql-lfg-card-art', source)
        self.assertIn('class="ql-game-art-cover"', source)
        self.assertIn("'For Your Games'", source)
        self.assertIn("'Starting Soon'", source)
        self.assertIn("'Active Now'", source)
        self.assertIn("'Your Communities'", source)
        self.assertIn("'All Groups'", source)
        self.assertIn('Broader group discovery across QuestLog.', source)
        self.assertIn('data-lfg-action="open-join"', source)
        self.assertIn("browse: 'true'", source)
        self.assertIn("page_size: '24'", source)
        self.assertIn('loadMoreGroups', source)
        self.assertIn("group.discovery_lane", source)
        self.assertNotIn("?limit=100", source)
        self.assertNotIn('function filterGroups()', source)

    def test_group_creation_is_progressive_and_keeps_canonical_submission(self):
        source = self.source('lfg_create.html')
        for step in range(1, 6):
            self.assertIn(f'data-create-step="{step}"', source)
            self.assertIn(f'data-create-progress="{step}"', source)
        self.assertIn('function renderCreateReview()', source)
        self.assertIn('duration_hours:', source)
        self.assertIn('timezone:', source)
        self.assertIn("{% url \"questlog_web_api_lfg\" %}", source)
        self.assertIn('broadcast_network: broadcastChecked', source)
        self.assertIn("'Shared with QuestLog Network'", source)
        self.assertIn("'Not broadcast to QuestLog Network'", source)
        self.assertIn("setAttribute('aria-current', 'step')", source)
        self.assertIn('id="gamingPlatform"', source)
        self.assertIn('id="communicationPreference"', source)
        self.assertIn('voice_service:', source)
        self.assertIn('function showCreateError(', source)
        self.assertNotIn('alert(', source)

    def test_every_game_uses_stable_shared_creation_controls(self):
        source = self.source('lfg_create.html')
        self.assertEqual(source.count('id="roleCompositionSection"'), 1)
        self.assertIn(
            "const roleSection = document.getElementById('roleCompositionSection');",
            source,
        )
        self.assertIn(
            "if (!section || !container || !roleSection || !useRoles || !rolesContainer || !groupSizeLabel)",
            source,
        )
        self.assertNotIn("getElementById('useRoles').closest(", source)
        self.assertIn('if (requestId !== gameOptionsRequestId) return;', source)

    def test_ffxiv_any_job_stays_visible_and_submits_only_an_allowed_value(self):
        node = shutil.which('node')
        if not node:
            self.skipTest('Node is required for the LFG browser script regression')
        harness = r"""
const assert = require('node:assert/strict');
const template = require('node:fs').readFileSync(0, 'utf8');
const source = name => template.match(new RegExp('^function ' + name + '\\([^]*?^}', 'm'))[0];
const document = {getElementById: () => null, querySelectorAll: () => [hidden]};
const hidden = {dataset: {field: 'Job'}, value: ''};
let summary;
function _setDataField(name, value) { hidden.value = value; }
function _ffxivSetSummary(name, value) { summary = value; }
const picker = new Function('FFXIV_JOBS', source('renderFFXIVJobPicker') + '\nreturn renderFFXIVJobPicker;')([]);
const select = eval('(' + source('_ffxivSelectJob') + ')');
const collect = eval('(' + source('collectSelections') + ')');
const wrapper = {querySelectorAll: () => []};
function anyMarkup(field) {
    picker(wrapper, field);
    assert.match(wrapper.innerHTML, /Any Job/);
    return wrapper.innerHTML.match(/id="ffxiv-job-any"[^>]+/)[0];
}
function pick(value, submission) {
    const button = {
        dataset: {jobValue: value, jobSubmission: submission},
        classList: {add() {}, remove() {}},
        setAttribute(name, value) { this[name] = value; },
    };
    select(button, wrapper);
    assert.equal(button['aria-pressed'], 'true');
}
pick('Paladin');
assert.deepEqual(collect(), {Job: 'Paladin'});
const optional = anyMarkup({required: false, choices: [{value: 'Paladin'}]});
assert.doesNotMatch(optional, / disabled/);
pick('Any', optional.match(/data-job-submission="([^"]*)"/)[1]);
assert.equal(summary, 'Any');
assert.deepEqual(collect(), {});
const required = anyMarkup({required: true, choices: [{value: 'Paladin'}]});
assert.match(required, / disabled/);
const explicit = anyMarkup({required: true, choices: [{value: 'Any'}]});
assert.doesNotMatch(explicit, / disabled/);
pick('Any', explicit.match(/data-job-submission="([^"]*)"/)[1]);
assert.deepEqual(collect(), {Job: 'Any'});
"""
        result = subprocess.run(
            [node, '-e', harness], input=self.source('lfg_create.html'),
            capture_output=True, text=True, timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_ffxiv_picker_uses_current_numbered_job_assets(self):
        source = self.source('lfg_create.html')
        self.assertIn("const XIVAPI_ASSET_BASE = 'https://v2.xivapi.com/api/asset", source)
        expected = {
            'PLD': '062019', 'WAR': '062021', 'DRK': '062032',
            'GNB': '062037', 'WHM': '062024', 'SCH': '062028',
            'AST': '062033', 'SGE': '062040', 'MNK': '062020',
            'DRG': '062022', 'NIN': '062030', 'SAM': '062034',
            'RPR': '062039', 'VPR': '062041', 'BRD': '062023',
            'MCH': '062031', 'DNC': '062038', 'BLM': '062025',
            'SMN': '062027', 'RDM': '062035', 'PCT': '062042',
            'BLU': '062036', 'BST': '062043',
        }
        for abbreviation, icon_id in expected.items():
            self.assertIn(
                f"abbr: '{abbreviation}', iconId: '{icon_id}'",
                source,
            )
        self.assertIn('ffxivJobIconUrl(job.iconId)', source)
        self.assertNotIn("https://xivapi.com/cj/1/", source)

    def test_journey_handoff_requires_explicit_objective_copy(self):
        create_source = self.source('lfg_create.html')
        journey_source = self.source('sl_run_detail.html')
        self.assertIn('This objective stays private unless you choose', create_source)
        self.assertIn('function useJourneyObjective()', create_source)
        self.assertIn('?journey={{ token|urlencode }}', journey_source)

    def test_group_detail_shows_decision_context(self):
        source = self.source('lfg_detail.html')
        self.assertIn('What this group is doing', source)
        self.assertIn("if (g.duration_hours)", source)
        self.assertIn("if (g.creator_name)", source)
        self.assertIn("if (g.community_name)", source)

    def test_my_activity_is_action_oriented(self):
        source = self.source('lfg_my_groups.html')
        for lane in ('attention', 'now', 'upcoming', 'created', 'history'):
            self.assertIn(f'data-activity-lane="{lane}"', source)
        self.assertIn('Action Needed', source)
        self.assertIn('Playing Now', source)
        self.assertIn('Upcoming', source)
        self.assertIn('Created by You', source)
        self.assertIn('History', source)
        self.assertIn('role="tablist"', source)
        self.assertIn('Archived', source)
        self.assertEqual(source.count('role="tab"'), 6)
        self.assertIn("setAttribute('aria-selected'", source)
        self.assertIn('group.attention_reasons', source)

    def test_dynamic_group_results_announce_loading_state(self):
        for name, container, status in (
            ('lfg_browse.html', 'groupsList', 'groupsStatus'),
            ('lfg_my_groups.html', 'myGroupsList', 'myGroupsStatus'),
        ):
            with self.subTest(template=name):
                source = self.source(name)
                self.assertIn(
                    f'id="{container}"', source,
                )
                self.assertIn(f'id="{status}"', source)
                self.assertIn('aria-live="polite"', source)
                self.assertIn("setAttribute('aria-busy', 'false')", source)

    def test_players_uses_consistent_player_language(self):
        source = self.source('gamers.html')
        self.assertIn('Browse Players', source)
        self.assertIn('Find Players by Game', source)
        self.assertNotIn('Browse Gamers', source)

    def test_redesign_copy_uses_group_not_crew(self):
        for name in (
            'partials/play_together_nav.html',
            'lfg_browse.html',
            'lfg_create.html',
            'lfg_detail.html',
            'lfg_my_groups.html',
        ):
            with self.subTest(template=name):
                self.assertNotIn('crew', self.source(name).lower())

    def test_primary_templates_render_with_the_shared_shell(self):
        user = SimpleNamespace(
            id=1,
            username='tester',
            display_name='Tester',
            avatar_url='',
            is_admin=False,
            is_mod=False,
            is_live=False,
        )
        cases = (
            ('lfg_browse.html', {
                'play_together_games': [],
                'member_community_ids': [],
            }),
            ('lfg_create.html', {
                'profile_games': [],
                'lfg_communities': [],
                'prefill_game': '',
            }),
            ('lfg_detail.html', {}),
            ('lfg_calendar.html', {'events_json': '[]'}),
            ('lfg_my_groups.html', {}),
            ('gamers.html', {}),
        )
        for name, extra in cases:
            context = {'web_user': user, 'active_page': 'lfg_browse', **extra}
            with self.subTest(template=name):
                html = render_to_string(f'questlog_web/{name}', context)
                self.assertIn('Play Together', html)

    def test_players_by_game_has_a_resilient_banner_chain(self):
        source = self.source('gamers.html')
        self.assertIn('function setCommunityPanelBanner(game, heroEl)', source)
        self.assertIn('#cp-hero-frame', source)
        self.assertIn('aspect-ratio: 16 / 9', source)
        self.assertNotIn('relative h-44 sm:h-48 overflow-hidden', source)
        self.assertIn("game.banner_url || ''", source)
        self.assertIn('library_hero.jpg', source)
        self.assertIn('/api/library/cover-fallback/?name=', source)
        self.assertIn('heroEl.onerror = tryNextSource', source)
        self.assertNotIn('Active LFG Groups', source)
        self.assertNotIn('Create LFG Group', source)
