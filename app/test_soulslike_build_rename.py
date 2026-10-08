from pathlib import Path

from django.test import SimpleTestCase


ROOT = Path(__file__).parent
TEMPLATE = (
    ROOT / 'questlog_web/templates/questlog_web/soulslike_builder.html'
)
VIEWS = ROOT / 'questlog_web/views_pages.py'


class SoulslikeBuildRenameTests(SimpleTestCase):
    def test_loaded_builder_sends_stable_build_id_when_saving(self):
        source = TEMPLATE.read_text(encoding='utf-8')
        save_source = source[
            source.index('function saveBuild(publicVisibility)'):
            source.index('// ── Start Run')
        ]

        self.assertIn('build_id: BUILD.id', save_source)
        self.assertIn('BUILD.id = Number.isFinite(parseInt(d.id, 10))', source)

    def test_web_save_updates_by_owned_id_and_allows_name_change(self):
        source = VIEWS.read_text(encoding='utf-8')
        endpoint = source[
            source.index('def api_sl_builds(request):'):
            source.index('def api_sl_build_delete(', source.index(
                'def api_sl_builds(request):'
            ))
        ]

        self.assertIn("requested_build_id = safe_int(data.get('build_id'), None)", endpoint)
        self.assertIn('WHERE id=:bid AND user_id=:uid', endpoint)
        self.assertIn('name=:name, description=:desc', endpoint)
        self.assertIn("'renamed': old_name != name", endpoint)
        self.assertIn("'renamed_runs': renamed_runs", endpoint)

    def test_build_rename_does_not_overwrite_a_custom_journey_name(self):
        source = VIEWS.read_text(encoding='utf-8')
        helper = source[
            source.index('def _rename_linked_active_runs('):
            source.index('def _sync_linked_run_build_items(', source.index(
                'def _rename_linked_active_runs('
            ))
        ]

        self.assertIn('ended_at IS NULL', helper)
        self.assertIn('build_name=:new_name', helper)
        self.assertIn('build_id=COALESCE(build_id, :bid)', helper)
        self.assertIn('AND build_name=:old_name', helper)
        self.assertIn('build_id=:bid OR build_id IS NULL', helper)

    def test_share_setting_updates_active_linked_run_visibility(self):
        source = VIEWS.read_text(encoding='utf-8')
        helper = source[
            source.index('def _sync_linked_active_run_visibility('):
            source.index('def _sync_linked_run_build_items(', source.index(
                'def _sync_linked_active_run_visibility('
            ))
        ]
        self.assertIn('SET is_public=:is_public', helper)
        self.assertIn('ended_at IS NULL', helper)
        self.assertIn('COALESCE(is_archived, 0) != 2', helper)
        self.assertGreaterEqual(
            source.count('_sync_linked_active_run_visibility('), 3
        )

    def test_build_delete_archives_legacy_name_linked_active_runs(self):
        source = VIEWS.read_text(encoding='utf-8')
        delete_source = source[
            source.index('def api_sl_build_delete(request, build_id):'):
            source.index('def api_sl_build_detail_desktop(', source.index(
                'def api_sl_build_delete(request, build_id):'
            ))
        ]

        self.assertEqual(
            delete_source.count(
                'build_id=:bid OR (build_id IS NULL AND build_name=:name)'
            ),
            2,
        )
        self.assertEqual(delete_source.count('ended_at IS NULL'), 2)
