from django.test import SimpleTestCase

from app.questlog_web.models import WebUser


class ProfileCommunityLinkModelTests(SimpleTestCase):
    def test_root_and_stoat_links_are_mapped_to_web_users(self):
        columns = WebUser.__table__.columns

        self.assertIn('root_url', columns)
        self.assertEqual(columns['root_url'].type.length, 500)
        self.assertTrue(columns['root_url'].nullable)

        self.assertIn('revolt_url', columns)
        self.assertEqual(columns['revolt_url'].type.length, 500)
        self.assertTrue(columns['revolt_url'].nullable)
