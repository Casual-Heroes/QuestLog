"""Journey browser regressions using only synthetic saved registrations."""
from unittest.mock import patch

from django.template.loader import render_to_string
from django.templatetags.static import static
from django.test import SimpleTestCase
from sqlalchemy.exc import SQLAlchemyError

from . import collection_web as web, progress


class CollectionWebTests(SimpleTestCase):
    def test_verified_paging_escapes_names_and_hides_private_rows(self):
        for page in (1, 2):
            native = dict(verified_count=48, tiles=[
                dict(name=f'<Example {i}>', icon='/icon/', url='/detail/') for i in range(24)
            ], previous='/previous/' if page == 2 else None, next='/next/' if page == 1 else None)
            data = dict(collection_tabs=[dict(label='Emotes')], collection_selected='emotes',
                        collection_title='Emotes', native_collection=native)
            for owner in (True, False):
                html = render_to_string('questlog_web/partials/ffxiv_journey_collections.html',
                                        dict(journey_progress=data, progress_owner=owner))
                self.assertEqual(html.count('<img '), 24 if owner else 0)
                self.assertNotIn('<Example', html)
                self.assertEqual('&lt;Example' in html, owner)
                self.assertEqual('Emotes · 48 verified' in html, owner)
                self.assertEqual(('Next →' if page == 1 else '← Previous') in html, owner)

    def test_verified_art_requires_exact_catalog_identity(self):
        icon = 'https://v2.xivapi.com/api/asset?format=webp&path=ui%2Ficon%2F001000%2F001012_hr1.tex'
        rows = [dict(id=i, name='Dance') for i in range(1, 5)]
        with patch.object(web._catalog, 'connect') as connect:
            connect.return_value.__enter__.return_value.execute.return_value = [
                (1, 'Dance', '{"icon":"' + icon + '"}'), (2, 'Changed', '{"icon":"' + icon + '"}'),
                (3, 'Dance', '{"icon":"https://invalid.example/bad"}')]
            tiles = web.verified_tiles('emotes', rows)
            self.assertEqual([tile.get('icon') for tile in tiles], [icon, None, None, None])
            self.assertNotIn('url', tiles[1])
            self.assertNotIn('icon', rows[0])
            self.assertEqual(web.verified_tiles('beastmaster_bestiary', rows), rows)
            connect.side_effect = SQLAlchemyError()
            self.assertEqual(web.verified_tiles('emotes', rows), rows)

    def test_only_unique_unlocks_get_roll_icons(self):
        rows = [dict(id=i, icon='obsolete') for i in range(1, 4)]
        with (patch.object(web._catalog, 'connect') as connect,
              patch.object(web.item_catalog, 'open_catalog'),
              patch.object(web.presentation, 'asset_href', return_value='/item-art/') as resolve):
            connect.return_value.__enter__.return_value.execute.return_value = [(1, 52), (2, 53), (2, 54)]
            web.roll_icons(rows)
            self.assertEqual([row['icon'] for row in rows], ['/item-art/', None, None])
            resolve.assert_called_once()
            connect.side_effect = SQLAlchemyError()
            web.roll_icons(rows)
            self.assertTrue(all(row['icon'] is None for row in rows))

    def test_only_exact_positive_evidence_in_catalog(self):
        rows = [dict(id=i, name='Example', status='Complete' if i == 1 else '') for i in range(1, 4)]
        saved = [('achievements', 1, 20), ('achievements', 2, 25)]
        with patch.object(web.companion_tracking, 'registration_observations', return_value=saved):
            web.mark_registered(None, {}, 'achievements', dict(rows=rows),
                                {1: 'Example', 2: 'Different', 3: 'Example'})
        self.assertEqual([row['status'] for row in rows], ['Complete · Tracker verified', '', ''])

    def test_pager_preserves_only_bounded_numbers(self):
        for raw in ('0', '1&other=1', '-1', '12345', ''):
            self.assertEqual(progress._page_params({'verified_page': raw}, 'verified_page'), {})
        self.assertEqual(progress._page_params({'verified_page': '2'}, 'verified_page'), {'verified_page': '2'})

    def test_only_approved_roll_ids_are_marked(self):
        rows = [dict(id=i, status='') for i in (1, 2)]
        with (patch.object(web.companion_tracking, 'registration_observations',
                           return_value=[('orchestrion_rolls', i, 22) for i in (1, 2)]),
              patch.object(web.companion_tracking, 'approved_ids', return_value=({2}, 'revision'))):
            web.mark_registered(None, {}, 'orchestrion_rolls', dict(rows=rows))
        self.assertEqual([r['status'] for r in rows], ['', 'Tracker verified'])

    def test_browse_catalog_does_not_duplicate_the_visible_verified_list(self):
        data = dict(collection_tabs=[dict(label='Emotes')], collection_selected='emotes',
                    expanded_collections=dict(has_verified_list=True, available=True, total=201,
                                              title='Emotes', rows=[dict(name='Dance')]))
        template = 'questlog_web/partials/ffxiv_journey_collections.html'
        html = render_to_string(template, dict(journey_progress=data, progress_owner=True))
        self.assertIn('data-collection-disclosure="catalog-emotes">', html)
        self.assertIn('Browse full catalog · 201', html)
        data['expanded_collections']['previous'] = '/previous/'
        html = render_to_string(template, dict(journey_progress=data, progress_owner=True))
        self.assertIn('data-collection-disclosure="catalog-emotes" open>', html)

    def test_bestiary_catalog_pages_are_not_ownership_evidence(self):
        names = web.expanded_collections._catalog()['beastmaster_bestiary'][1]
        pages = [progress._bestiary_page(names, {'collection_page': str(n), 'verified_page': '2'})
                 for n in range(1, 4)]
        self.assertEqual([len(p['rows']) for p in pages], [20, 20, 10])
        self.assertIsNone(pages[0]['previous'])
        self.assertIsNone(pages[-1]['next'])
        self.assertIn('verified_page=2', pages[0]['next'])
        rows = [row for page in pages for row in page['rows']]
        for key, row in enumerate(rows, 1):
            self.assertEqual(row['id'], key)
            self.assertEqual(row['icon'], static(f'ffxiv/bestiary/{242000 + key}.webp'))
            self.assertEqual(row['url'], f'/ffxiv/collections/beastmaster_bestiary/{key}/')
            self.assertFalse(row['status'])
        with patch.object(web.companion_tracking, 'registration_observations',
                          return_value=[('beastmaster_bestiary', 50, 10)]):
            for page in pages:
                web.mark_registered(None, {}, 'beastmaster_bestiary', page, names)
        self.assertEqual([row['id'] for row in rows if row['status']], [50])

    def test_bestiary_art_does_not_extend_to_unknown_ids_or_labels(self):
        invalid = [dict(id=1, name='Other'), dict(id=51, name='Other'), dict(id=0, name='Other')]
        self.assertEqual(web.verified_tiles('beastmaster_bestiary', invalid), invalid)

    def test_bestiary_saved_cards_are_linked_only_for_the_owner(self):
        category = 'beastmaster_bestiary'
        names = web.expanded_collections._catalog()[category][1]
        rows = [dict(id=i, name=names[i]) for i in range(1, 51)]
        tiles = web.verified_tiles(category, rows)
        data = dict(collection_tabs=[dict(label='Bestiary')], collection_selected=category,
                    native_collection=dict(verified_count=50, tiles=tiles))
        for owner in (True, False):
            html = render_to_string('questlog_web/partials/ffxiv_journey_collections.html',
                                    dict(journey_progress=data, progress_owner=owner))
            for key in names:
                self.assertEqual(f'href="/ffxiv/collections/{category}/{key}/"' in html, owner)
        self.assertTrue(all('url' not in row and 'icon' not in row for row in rows))
