from pathlib import Path

from django.test import SimpleTestCase
from django.urls import resolve, reverse

from app.questlog_web import views_pages
from app.questlog_web.soulslike_build_history import (
    ARCHIVE_RETENTION_SECONDS,
    PROTECTED_VERSION_COUNT,
    history_ids_to_prune,
    present_history,
    snapshot_from_row,
)


ROOT = Path(__file__).parent
TEMPLATE = (
    ROOT / 'questlog_web/templates/questlog_web/soulslike_builder.html'
)
SCHEMA_COMMAND = (
    ROOT / 'management/commands/ensure_soulslike_build_history.py'
)
NRFTW_BUILDER = (
    ROOT / 'no_rest_for_the_wicked/static/questlog_web/nrftw_builder.js'
)


class SoulslikeBuildHistoryTests(SimpleTestCase):
    def test_owned_history_route_resolves_before_share_token_detail(self):
        path = reverse(
            'api_sl_build_history',
            kwargs={'build_id': 42},
        )
        self.assertEqual(path, '/api/soulslike/builds/42/history/')
        self.assertIs(resolve(path).func, views_pages.api_sl_build_history)

    def test_public_history_route_uses_share_token(self):
        path = reverse(
            'api_sl_public_build_history',
            kwargs={'share_token': 'shared-build-token'},
        )
        self.assertEqual(
            path, '/api/soulslike/builds/shared-build-token/history/',
        )
        self.assertIs(
            resolve(path).func, views_pages.api_sl_public_build_history,
        )

    def test_owner_can_delete_only_an_unplayed_noncurrent_revision(self):
        path = reverse(
            'api_sl_build_history_delete',
            kwargs={'build_id': 42, 'version': 7},
        )
        self.assertEqual(path, '/api/soulslike/builds/42/history/7/')
        self.assertIs(
            resolve(path).func, views_pages.api_sl_build_history_delete,
        )

        source = (ROOT / 'questlog_web/views_pages.py').read_text(
            encoding='utf-8'
        )
        delete_view = source[
            source.index('def api_sl_build_history_delete('):
            source.index('def _sl_build_intelligence_performance(')
        ]
        self.assertIn("AND user_id=:uid", delete_view)
        self.assertIn("if version == max(versions)", delete_view)
        self.assertIn("if usage.get('has_activity')", delete_view)
        self.assertIn('DELETE FROM sl_run_build_segments', delete_view)

    def test_comparison_picker_only_includes_versions_with_play_time(self):
        source = (ROOT / 'questlog_web/views_pages.py').read_text(
            encoding='utf-8'
        )
        intelligence = source[
            source.index('def api_sl_build_intelligence('):
            source.index('def api_sl_public_build_history(')
        ]
        self.assertIn('usage_by_version', intelligence)
        self.assertGreaterEqual(
            intelligence.count(".get('play_seconds') or 0"), 2,
        )

    def test_snapshot_captures_er_and_err_build_defining_fields(self):
        row = {
            'name': 'Spellblade',
            'description': 'Test build',
            'class_id': 2,
            'total_level': 125,
            'playstyle_tag': 'pve',
            'is_public': 1,
            'vigor': 50,
            'mind': 25,
            'endurance': 20,
            'strength': 16,
            'dexterity': 20,
            'intelligence': 60,
            'faith': 8,
            'arcane': 9,
            'rh1_weapon_id': 101,
            'rh1_aow_name': 'Carian Grandeur',
            'rh1_affinity': 'Magic',
            'weapon_upgrade_levels': '{"rh1":17}',
            'rh1_enkindle_affix': 'Brutal',
            'rh1_enkindle_rarity': 'rare',
            'talisman_1_id': 201,
            'spells': '[1,10002]',
            'fortune_name': 'Fortune of the Stars',
            'minor_fortune_name': 'Minor Fortune',
            'curio_selections': '{"slot_1":7}',
            'rune_inventory': '[{"rune":"A"}]',
        }

        er = snapshot_from_row(row, 'elden_ring')
        err = snapshot_from_row(row, 'err')

        self.assertEqual(er['vigor'], 50)
        self.assertEqual(er['rh1_weapon_id'], 101)
        self.assertEqual(er['weapon_upgrade_levels'], {'rh1': 17})
        self.assertEqual(er['talisman_1_id'], 201)
        self.assertEqual(er['spells'], [1, 10002])
        self.assertNotIn('fortune_name', er)
        self.assertEqual(err['fortune_name'], 'Fortune of the Stars')
        self.assertEqual(err['curio_selections'], {'slot_1': 7})
        self.assertEqual(err['rh1_enkindle_affix'], 'Brutal')

    def test_lifecycle_is_current_old_then_archived(self):
        now = 2_000_000_000
        rows = [
            {
                'version_number': version,
                'created_at': now - (index * 60),
                'changes_json': '[]',
                'change_reason': 'save',
            }
            for index, version in enumerate(range(7, 0, -1))
        ]

        versions = present_history(rows, now)

        self.assertEqual(versions[0]['status'], 'current')
        self.assertEqual(versions[1]['status'], 'old')
        self.assertTrue(all(v['status'] == 'archived' for v in versions[2:]))
        self.assertTrue(versions[4]['retention_protected'])
        self.assertFalse(versions[5]['retention_protected'])
        self.assertEqual(
            versions[5]['expires_at'],
            rows[5]['created_at'] + ARCHIVE_RETENTION_SECONDS,
        )

    def test_six_month_cleanup_always_keeps_three_archived_versions(self):
        now = 2_000_000_000
        old = now - ARCHIVE_RETENTION_SECONDS - 1
        rows = [
            {'id': index + 1, 'created_at': old}
            for index in range(8)
        ]

        self.assertEqual(PROTECTED_VERSION_COUNT, 5)
        self.assertEqual(history_ids_to_prune(rows, now), [6, 7, 8])

        rows[6]['created_at'] = now - 60
        self.assertEqual(history_ids_to_prune(rows, now), [6, 8])

    def test_history_schema_is_game_scoped_and_version_unique(self):
        source = SCHEMA_COMMAND.read_text(encoding='utf-8')
        self.assertIn('CREATE TABLE IF NOT EXISTS sl_er_build_history', source)
        self.assertIn('payload_json LONGTEXT NOT NULL', source)
        self.assertIn('changes_json LONGTEXT NOT NULL', source)
        self.assertIn('(game_key, build_id, version_number)', source)

    def test_builder_exposes_compact_history_button_and_side_panel(self):
        source = TEMPLATE.read_text(encoding='utf-8')
        self.assertIn('id="build-history-button"', source)
        self.assertIn('id="build-history-panel"', source)
        self.assertIn('data-builder-action="restore-history"', source)
        self.assertIn('async function readBuildHistoryResponse', source)
        self.assertIn('temporarily unavailable (HTTP ${response.status})', source)
        self.assertIn("const summary = version.summary || {}", source)
        self.assertIn('summary.rh1_name', source)
        self.assertIn('summary.lh1_name', source)
        self.assertIn('summary.class_name', source)
        self.assertIn("const publicView = !!window._viewOnlyBuild?.is_public", source)
        self.assertIn("!!data.can_restore", source)
        self.assertIn('See how this public build has evolved', source)
        self.assertIn('Played revisions are kept', source)
        self.assertIn('Saved-only revisions can be removed', source)
        self.assertIn('data-builder-action="delete-history"', source)
        self.assertIn('Only versions with recorded play time appear here', source)
        self.assertIn('Your current build will remain in history', source)

    def test_history_panel_stays_above_its_click_to_close_backdrop(self):
        source = TEMPLATE.read_text(encoding='utf-8')
        overlay = source[source.index('id="build-history-overlay"'):][:250]
        panel = source[source.index('id="build-history-panel"'):][:300]

        self.assertIn('z-[70]', overlay)
        self.assertIn('data-builder-action="close-history"', overlay)
        self.assertIn('z-[80]', panel)
        self.assertNotIn('z-[71]', panel)
        self.assertIn('<details class="mt-3', source)
        self.assertIn('data-builder-action="restore-history"', source)

    def test_nrftw_uses_shared_history_drawer_with_patch_pinning(self):
        template = TEMPLATE.read_text(encoding='utf-8')
        builder = NRFTW_BUILDER.read_text(encoding='utf-8')

        self.assertIn('window.nrftwBuilderHistoryAvailable', builder)
        self.assertIn('window.nrftwBuilderOpenHistory', builder)
        self.assertIn('function syncNrftwHistoryButton()', builder)
        self.assertIn("button.classList.toggle('hidden', !state.shareToken)", builder)
        self.assertIn('NRFTW pinned build versions', builder)
        self.assertIn("middleStatus:'Outdated'", builder)
        self.assertIn(
            'Each revision stays pinned to its original Steam build and '
            'calculator.', builder,
        )
        self.assertIn('Compare previous', builder)
        self.assertIn('Hide comparison', builder)
        self.assertIn('Compare to Rev.', builder)
        self.assertIn("['Level', summary.level || 1]", builder)
        self.assertIn("['Class', summary.class_name", builder)
        self.assertIn("['Weapon Set 1', summary.weapon_set_1", builder)
        self.assertIn("['Weapon Set 2', summary.weapon_set_2", builder)
        self.assertIn('data-nrftw-revision-comparison', builder)
        self.assertIn("compare.dataset.builderAction = 'compare-nrftw-revision'", builder)
        self.assertIn('window.nrftwBuilderCompareRevision', builder)
        self.assertIn("action === 'compare-nrftw-revision'", template)
        self.assertIn('result.comparison?.changes', builder)
        self.assertIn("BUILD.game === 'nrftw'", template)
        self.assertIn('window.nrftwBuilderOpenHistory?.()', template)
        self.assertIn('id="build-history-middle-status"', template)

    def test_nrftw_history_hides_internal_release_and_profile_ids(self):
        builder = NRFTW_BUILDER.read_text(encoding='utf-8')
        history = builder[
            builder.index('function renderHistoryDrawer('):
            builder.index('async function archiveBuild(', builder.index(
                'function renderHistoryDrawer('
            ))
        ]

        self.assertIn('revision.patch_label', history)
        self.assertNotIn('revision.release_id', history)
        self.assertNotIn('revision.calculation_profile', history)

    def test_nrftw_picker_clears_stale_search_when_category_changes(self):
        builder = NRFTW_BUILDER.read_text(encoding='utf-8')
        picker_change = builder[
            builder.index('function setPickerType('):
            builder.index('function playerLabel(', builder.index(
                'function setPickerType('
            ))
        ]

        self.assertIn("search.value = ''", picker_change)
        self.assertIn("setPickerType('gems')", builder)

    def test_web_and_desktop_saves_record_versions(self):
        source = (ROOT / 'questlog_web/views_pages.py').read_text(
            encoding='utf-8'
        )
        web = source[
            source.index('def api_sl_builds(request):'):
            source.index('def api_sl_build_history(', source.index(
                'def api_sl_builds(request):'
            ))
        ]
        desktop = source[
            source.index('def api_sl_builds_desktop(request):'):
        ]

        self.assertGreaterEqual(web.count('_record_sl_build_snapshot('), 3)
        self.assertGreaterEqual(desktop.count('_record_sl_build_snapshot('), 3)
        self.assertIn("reason='created'", web)
        self.assertIn("reason='created'", desktop)

    def test_desktop_history_is_api_key_owned_and_can_return_snapshot(self):
        source = (ROOT / 'questlog_web/views_pages.py').read_text(
            encoding='utf-8'
        )
        history = source[
            source.index('def api_sl_build_history_desktop('):
            source.index("_SL_BUILD_TABLES = {", source.index(
                'def api_sl_build_history_desktop('
            ))
        ]

        self.assertIn('_check_app_version(request)', history)
        self.assertIn('_resolve_api_key_user(request)', history)
        self.assertIn('AND user_id=:uid', history)
        self.assertIn("request.GET.get('version')", history)
        self.assertIn("response['snapshot'] = snapshot", history)
        self.assertIn("'can_restore': True", history)

    def test_desktop_restore_updates_stable_build_and_records_restore(self):
        source = (ROOT / 'questlog_web/views_pages.py').read_text(
            encoding='utf-8'
        )
        desktop = source[source.index('def api_sl_builds_desktop(request):'):]

        self.assertIn("data.get('build_id')", desktop)
        self.assertIn('WHERE id=:bid AND user_id=:uid FOR UPDATE', desktop)
        self.assertIn('name=:name, description=:desc', desktop)
        self.assertIn("data.get('history_restore_version')", desktop)
        self.assertIn("'restore'", desktop)

    def test_public_history_is_read_only_and_excludes_private_snapshots(self):
        source = (ROOT / 'questlog_web/views_pages.py').read_text(
            encoding='utf-8'
        )
        public_history = source[
            source.index('def api_sl_public_build_history('):
            source.index('def api_sl_build_delete(', source.index(
                'def api_sl_public_build_history('
            ))
        ]

        self.assertIn('share_token=:token AND is_public=1', public_history)
        self.assertIn("if not snapshot.get('is_public')", public_history)
        self.assertIn('if len(public_rows) == 2', public_history)
        self.assertIn("'can_restore': False", public_history)
        self.assertNotIn("response['snapshot']", public_history)
