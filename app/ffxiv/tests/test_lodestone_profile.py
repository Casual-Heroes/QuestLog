from types import SimpleNamespace
from datetime import date
from unittest.mock import patch

from bs4 import BeautifulSoup
from django.test import SimpleTestCase, override_settings
from django.core.cache import cache

from app.ffxiv import lodestone_profile


@override_settings(CACHES={
    'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'},
})
class LodestoneProfileTests(SimpleTestCase):
    def test_featured_company_reads_public_fields_and_caches_the_summary(self):
        markup = '''
            <p class="entry__freecompany__name">Fixture Company</p>
            <div class="entry__freecompany__crest"><img src="https://lds-img.finalfantasyxiv.com/base.png"><img src="https://img2.finalfantasyxiv.com/crest.png"></div>
            <p class="entry__freecompany__gc">Immortal Flames &lt;Respected&gt;</p>
            <p class="entry__freecompany__gc"><i data-tooltip="Home World"></i>Halicarnassus [Dynamis]</p>
            <p class="freecompany__text__tag">«Hero»</p>
            <h3 class="heading--lead">Formed</h3><p><script>ldst_strftime(1778160931, 'YMD');</script></p>
            <h3 class="heading--lead">Company Slogan</h3><p>Fixture slogan</p>
            <h3 class="heading--lead">Rank</h3><p>6</p>
            <h3 class="heading--lead">Active Members</h3><p>4</p>
            <h3 class="heading--lead">Estate Profile</h3>
            <p class="freecompany__estate__none">No Estate or Plot</p>
            <h3 class="heading--lead">Recruitment</h3><p>Closed</p>
            <h3 class="heading--lead">Active</h3><p>Always</p>
            <h3 class="heading--lead">Ranking</h3><table><tr><th>Weekly Rank:-- (previous week)</th></tr>
            <tr><th>Monthly Rank:1,234 (previous month)</th></tr></table>
            <div class="freecompany__reputation"><p class="freecompany__reputation__gcname">Immortal Flames</p>
              <p class="freecompany__reputation__rank">Respected</p></div>
            <h3 class="heading--lead">Focus</h3><ul class="freecompany__focus_icon">
              <li class="freecompany__focus_icon--off"><p>Hardcore</p></li>
              <li><img src="https://example.invalid/asset.png"><p>Casual</p></li>
            </ul>
            <h3 class="heading--lead">Seeking</h3><ul class="freecompany__focus_icon"><li><p>Tank</p></li></ul>
        '''
        with patch.object(lodestone_profile, 'cache') as store:
            store.get.return_value = None
            with patch.object(lodestone_profile, '_public_page', return_value=BeautifulSoup(markup, 'html.parser')) as fetch:
                summary = lodestone_profile.casual_heroes_company({})
            fetch.assert_called_once_with(lodestone_profile.CASUAL_HEROES_FC_PATH, {})
            self.assertEqual(summary, {
                'name': 'Fixture Company', 'world': 'Halicarnassus [Dynamis]',
                'slogan': 'Fixture slogan', 'rank': '6', 'members': '4',
                'estate': 'No Estate or Plot', 'recruitment': 'Closed',
                'active': 'Always', 'formed': date(2026, 5, 7), 'tag': '«Hero»',
                'affiliation': 'Immortal Flames <Respected>',
                'crest': ['https://lds-img.finalfantasyxiv.com/base.png', 'https://img2.finalfantasyxiv.com/crest.png'],
                'weekly_rank': 'No rank reported', 'monthly_rank': '1,234',
                'reputation': [{'name': 'Immortal Flames', 'rank': 'Respected', 'icon': ''}],
                'focus': [{'name': 'Casual', 'icon': ''}], 'seeking': [{'name': 'Tank', 'icon': ''}],
            })
            store.set.assert_called_once_with('ffxiv:lodestone:casual-heroes-company:v2', summary, timeout=600)

    def test_public_fields_and_exact_character_gear(self):
        page = BeautifulSoup('''
            <div class="character__profile">
              <div class="character__profile__data__detail">
                <p class="character-block__title">Grand Company</p>
                <p>Immortal Flames / Second Flame Lieutenant</p>
              </div>
              <table class="character__param__list"><tr><th>Intelligence</th><td>3132</td></tr></table>
              <div class="character__class__data"><p>LEVEL 92</p></div>
              <div class="js__db_tooltip" data-lazy_load_url="/lodestone/character/123/equipment/tooltip/0">
                <img class="character__item_icon__img" src="https://lds-img.finalfantasyxiv.com/item.png">
              </div>
              <div class="js__db_tooltip" data-lazy_load_url="/lodestone/character/456/equipment/tooltip/0">
                <img class="character__item_icon__img" src="https://lds-img.finalfantasyxiv.com/other.png">
              </div>
            </div>
        ''', 'html.parser')
        profile = lodestone_profile.parse_public_profile(page, '123')
        self.assertEqual(profile['details'][0]['value'], 'Immortal Flames / Second Flame Lieutenant')
        self.assertEqual(profile['attributes'], [{'label': 'Intelligence', 'value': '3132'}])
        self.assertEqual(profile['job_level'], 92)
        self.assertEqual(len(profile['gear']), 1)

        tooltip = '''
            <h2 class="db-tooltip__item__name">Lar Rapier<span class="icon">HQ</span></h2>
            <a class="db-tooltip__item__mirage__btn" href="/lodestone/playguide/db/item/d7e5a3f597e/">Glamour</a>
            <div class="db-tooltip__bt_item_detail">
              <a href="/lodestone/playguide/db/item/8b865f803a4/?hq=1">Item details</a>
            </div>
            <p class="db-tooltip__item__level">Item Level 645</p>
        '''
        with patch.object(lodestone_profile.requests, 'get', return_value=SimpleNamespace(status_code=200, text=tooltip)) as get:
            lodestone_profile.add_equipped_item_details(profile, {})
        self.assertEqual(
            get.call_args.args[0], 'https://na.finalfantasyxiv.com/lodestone/character/123/equipment/tooltip/0',
        )
        self.assertEqual(profile['gear'][0]['name'], 'Lar Rapier')
        self.assertEqual(
            profile['gear'][0]['database_url'],
            'https://na.finalfantasyxiv.com/lodestone/playguide/db/item/8b865f803a4/',
        )
        self.assertEqual(profile['gear'][0]['item_level'], 645)
        self.assertFalse(profile['gear_partial'])

    def test_temporary_error_preserves_profile_and_private_profile_replaces_it(self):
        character = SimpleNamespace(id=1, user_id=2, lodestone_id='123')
        other_account = SimpleNamespace(id=2, user_id=3, lodestone_id='123')
        lodestone_profile.store_snapshot(character, {'gear': [{'slot': 'Main hand'}]})
        lodestone_profile.store_snapshot(character, None)

        self.assertTrue(lodestone_profile.read_snapshot(character)['stale'])
        self.assertEqual(lodestone_profile.read_snapshot(other_account), {})

        private = lodestone_profile.parse_public_profile(
            BeautifulSoup('<p>This character profile is private.</p>', 'html.parser'), '123',
        )
        lodestone_profile.store_snapshot(character, private)
        lodestone_profile.store_snapshot(character, None)
        self.assertEqual(lodestone_profile.read_snapshot(character), {'private': True})

    def test_legacy_ring_link_requires_one_exact_equipped_item(self):
        item = {'slot': 'Ring', 'name': 'Test Ring', 'item_level': 650}
        first = 'https://na.finalfantasyxiv.com/lodestone/playguide/db/item/0123456789a/'
        second = 'https://na.finalfantasyxiv.com/lodestone/playguide/db/item/0123456789b/'

        def read_item(current, headers):
            main_match = current['tooltip_path'].endswith('/11')
            current.update(name='Test Ring', item_level=650 if main_match else 640,
                           database_url=first if main_match else second)
            return True

        with patch.object(lodestone_profile, 'read_equipped_item', side_effect=read_item):
            self.assertEqual(lodestone_profile.resolve_legacy_gear_url('123', item, {}), first)
            self.assertIsNone(lodestone_profile.resolve_legacy_gear_url('123', {**item, 'item_level': None}, {}))
            self.assertIsNone(lodestone_profile.resolve_legacy_gear_url('123', {**item, 'item_level': 660}, {}))

    def test_cache_clear_and_incomplete_refresh_preserve_last_saved_gear(self):
        character = SimpleNamespace(id=1, user_id=2, lodestone_id='123')
        gear = [{'slot': 'Main hand', 'name': 'Lar Rapier'}]
        lodestone_profile.store_snapshot(character, {'gear': gear})
        cache.clear()
        lodestone_profile.store_snapshot(character, {'gear': [], 'job_level': 92})
        profile = lodestone_profile.read_snapshot(character)
        self.assertEqual(profile['gear'], gear)
        self.assertEqual(profile['job_level'], 92)
        self.assertTrue(profile['gear_stale'])
        lodestone_profile.store_snapshot(character, {'gear': [{'name': 'New Rapier'}]})
        self.assertNotIn('gear_stale', lodestone_profile.read_snapshot(character))

    def test_legacy_snapshot_remains_readable_during_transition(self):
        character = SimpleNamespace(id=1, user_id=2, lodestone_id='123')
        key = lodestone_profile._snapshot_key(character)
        cache.set(key, {'gear': [{'name': 'Old Rapier'}]})
        lodestone_profile.store_snapshot(character, {'private': True})
        self.assertEqual(lodestone_profile.read_snapshot(character), {'private': True})
