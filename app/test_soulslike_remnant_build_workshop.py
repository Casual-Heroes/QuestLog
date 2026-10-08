from django.template.loader import get_template
from django.test import RequestFactory, SimpleTestCase


class RemnantBuildWorkshopTests(SimpleTestCase):

    def _request(self):
        request = RequestFactory().get('/soulslike/my-builds/')
        request.csp_nonce = 'test-nonce'
        return request

    def test_current_remnant_build_is_not_presented_as_legacy(self):
        build = {
            'id': 7,
            'name': 'Ritualist Elemental GOD',
            'game_key': 'remnant_2',
            'game_short': 'R2',
            'game_label': 'Remnant 2',
            'game': 'remnant_2',
            'game_mode': 'retail',
            'status': 'draft',
            'status_label': 'Draft',
            'is_public': False,
            'updated': 'Sep 20, 2026',
            'playstyle': 'Ritualist / Invoker',
            'edit_url': (
                '/soulslike/builder/?load=remnant-share-token&game=remnant_2'
            ),
            'delete_url': '/api/r2/builds/7/delete/',
        }
        content = get_template(
            'questlog_web/sl_my_builds.html'
        ).render({
            'request': self._request(),
            'builds': [build],
            'in_use_builds': [],
            'draft_builds': [build],
            'tested_builds': [],
            'archived_builds': [],
            'in_use_groups': [],
            'draft_groups': [{
                'key': 'remnant_2', 'label': 'Remnant 2', 'short': 'R2',
                'builds': [build],
            }],
            'tested_groups': [],
            'archived_groups': [],
            'public_build_count': 0,
            'r2_builds': [],
        })

        self.assertIn('Drafts', content)
        self.assertIn('Remnant 2', content)
        self.assertIn('1 build', content)
        self.assertIn('Ritualist / Invoker', content)
        self.assertIn(
            '/soulslike/builder/?load=remnant-share-token&amp;game=remnant_2',
            content,
        )
        self.assertNotIn('Legacy Remnant 2 Builds', content)
        self.assertNotIn('Builder offline', content)
        self.assertNotIn('Your workshop is ready.', content)
        self.assertIn("deleteBuild('7', 'remnant_2'", content)
        self.assertIn("gameKey==='remnant_2'", content)
        self.assertIn("'/api/r2/builds/'+id+'/delete/'", content)

    def test_every_unified_workshop_card_has_an_owner_delete_control(self):
        builds = [
            {
                'id': index,
                'name': name,
                'game_key': game,
                'game_short': game.upper(),
                'game_label': game,
                'status': 'draft',
                'status_label': 'Draft',
                'is_public': False,
                'edit_url': '/builder/',
                'delete_url': delete_url,
            }
            for index, name, game, delete_url in (
                (1, 'ER', 'elden_ring', '/api/soulslike/builds/1/delete/?game=elden_ring'),
                (2, 'ERR', 'err', '/api/soulslike/builds/2/delete/?game=err'),
                (3, 'Wicked', 'nrftw', '/api/soulslike/nrftw/builds/3/delete/'),
                (4, 'Shell', 'mortal_shell_2', '/api/soulslike/mortal-shell-2/builds/4/delete/'),
                (5, 'Kliff', 'crimson_desert', '/api/soulslike/crimson-desert/builds/5/delete/'),
            )
        ]
        content = get_template(
            'questlog_web/sl_my_builds.html'
        ).render({
            'request': self._request(),
            'builds': builds,
            'in_use_builds': [],
            'draft_builds': builds,
            'tested_builds': [],
            'archived_builds': [],
            'in_use_groups': [],
            'draft_groups': [
                {
                    'key': build['game_key'],
                    'label': build['game_label'],
                    'short': build['game_short'],
                    'builds': [build],
                }
                for build in builds
            ],
            'tested_groups': [],
            'archived_groups': [],
            'public_build_count': 0,
            'r2_builds': [],
        })

        for build in builds:
            with self.subTest(game=build['game_key']):
                self.assertIn(f"deleteBuild('{build['id']}'", content)
        self.assertIn("gameKey==='mortal_shell_2'", content)
        self.assertIn("gameKey==='crimson_desert'", content)
        self.assertIn("/api/soulslike/mortal-shell-2/builds/", content)
        self.assertIn("/api/soulslike/crimson-desert/builds/", content)
        self.assertNotIn('mortalu002Dshellu002D2', content)
