import unittest
from .bridge import routes


class WoWDecisionRouteTests(unittest.TestCase):
    def test_wow_publisher_receives_request_for_missing_details(self):
        self.assertEqual(routes({'description': {'publisher': 'wow-addon',
                                               'recipients': ['windows-desktop', 'server-b-core']}},
                                'request_info'), ['addon'])

    def test_wow_only_decision_is_not_silently_unrouted(self):
        self.assertEqual(routes({'description': {'publisher': 'server-a',
                                               'recipients': ['wow-addon']}}, 'approve'),
                         ['addon', 'server_a'])

    def test_unknown_sender_is_not_guessed_from_a_wow_title(self):
        self.assertEqual(routes({'description': {'publisher': 'unknown', 'title': 'WoW update',
                                               'recipients': ['wow-addon']}}, 'request_info'), [])
