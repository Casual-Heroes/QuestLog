"""Regression coverage for the shared icon, permission boundary, and safe uploads."""
from contextlib import contextmanager
from hashlib import sha256
from io import BytesIO
from types import ModuleType, SimpleNamespace
from unittest.mock import patch

from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.http import Http404
from django.middleware.csrf import get_token
from django.template.loader import render_to_string
from django.test import RequestFactory, SimpleTestCase, override_settings
from django.urls import URLResolver, get_resolver, get_urlconf, reverse, set_urlconf
from PIL import Image, PngImagePlugin
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.admin_operations import views_site_icon
from app.questlog_web import site_icon
from app.questlog_web.models import WebSiteConfig, WebUser


@override_settings(CACHES={'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}})
class SiteIconTests(SimpleTestCase):
    def setUp(self):
        self.engine = create_engine('sqlite:///:memory:')
        WebSiteConfig.__table__.create(self.engine)
        self.addCleanup(self.engine.dispose)
        self.factory = RequestFactory()
        self.url = reverse('questlog_web_admin_site_icon')
        self.owner = WebUser(id=1, username='fixture-admin', is_admin=True, is_banned=False)
        self.enterContext(patch.object(site_icon, 'get_db_session', self.fixture_session))
        self.enterContext(patch('app.questlog_web.observability.capture_request_event'))
        self.alerts = self.enterContext(patch.object(views_site_icon, 'messages'))
        cache.delete(site_icon.KEY)
        self.addCleanup(cache.delete, site_icon.KEY)

    @contextmanager
    def fixture_session(self):
        with Session(self.engine) as db, db.begin():
            yield db

    def submit(self, action, upload=None, *, admin=True, superuser=True, signed_in=True, csrf=True):
        form = {'action': action}
        if upload:
            form['icon'] = upload
        request = self.factory.post(self.url, form, secure=True, HTTP_ACCEPT='application/json',
                                    HTTP_REFERER='https://testserver/admin/site-icon/')
        request.user = SimpleNamespace(is_authenticated=signed_in, is_superuser=superuser)
        if csrf:
            token = get_token(request)
            request.COOKIES['csrftoken'] = request.META['CSRF_COOKIE']
            request.META['HTTP_X_CSRFTOKEN'] = token
        owner = self.owner if admin else WebUser(id=2, is_admin=False, is_banned=False)
        with patch('app.questlog_web.helpers.get_web_user', return_value=owner if signed_in else None):
            return views_site_icon.manage(request)

    def picture(self, dimensions=(160, 80)):
        output = BytesIO()
        metadata = PngImagePlugin.PngInfo()
        metadata.add_text('fixture-metadata', 'strip this')
        Image.new('RGBA', dimensions, 'red').save(output, format='PNG', pnginfo=metadata)
        return SimpleUploadedFile('fixture.png', output.getvalue(), content_type='image/png')

    def test_preset_updates_both_shared_icon_locations_and_restore(self):
        self.assertIn('ql-logo.png', site_icon.icon_url())
        self.assertEqual(self.submit('christmas').status_code, 302)
        actual = site_icon.active_icon()
        self.assertEqual(actual, views_site_icon.CHRISTMAS_ICON.read_bytes())
        revision = sha256(actual).hexdigest()
        public_url = site_icon.icon_url()
        request = self.factory.get(self.url, secure=True)
        request.user = SimpleNamespace(is_authenticated=True, is_superuser=True)
        with patch('app.questlog_web.helpers.get_web_user', return_value=self.owner):
            admin_page = views_site_icon.manage(request)
        self.assertContains(admin_page, 'Use Christmas icon')
        self.assertContains(admin_page, 'Restore standard icon')
        self.assertContains(admin_page, f'src="{public_url}"')
        page = render_to_string('questlog_web/base_web.html', {'request': self.factory.get('/')})
        self.assertIn(f'rel="icon" type="image/png" href="{public_url}"', page)
        self.assertIn(f'src="{public_url}" alt="QuestLog"', page)
        reply = views_site_icon.public_icon(self.factory.get(public_url), revision)
        self.assertEqual(reply['Content-Type'], 'image/png')
        self.assertEqual(reply['X-Content-Type-Options'], 'nosniff')
        self.assertEqual(reply.content, actual)
        self.assertEqual(self.submit('restore').status_code, 302)
        self.assertIn('ql-logo.png', site_icon.icon_url())
        with self.assertRaises(Http404):
            views_site_icon.public_icon(self.factory.get(public_url), revision)

    def test_upload_is_normalized_and_invalid_files_keep_previous_icon(self):
        self.assertEqual(self.submit('upload', self.picture()).status_code, 302)
        selected = site_icon.active_icon()
        with Image.open(BytesIO(selected)) as image:
            self.assertEqual(image.size, (128, 128))
            self.assertNotIn('fixture-metadata', image.info)
            self.assertEqual(image.getpixel((0, 0))[3], 0)
            self.assertEqual(image.getpixel((64, 64)), (255, 0, 0, 255))
        invalid = [
            self.picture((2049, 1)),
            SimpleUploadedFile('fixture.png', b'<svg/>', content_type='image/png'),
            SimpleUploadedFile('fixture.png', bytes(site_icon.MAX_UPLOAD + 1), content_type='image/png'),
        ]
        for upload in invalid:
            with self.subTest(size=upload.size):
                self.assertEqual(self.submit('upload', upload).status_code, 302)
                self.assertEqual(site_icon.active_icon(), selected)
        self.assertEqual(self.alerts.error.call_count, len(invalid))

    def test_only_site_admin_with_superuser_session_and_csrf_can_write(self):
        for flags, status in [
            ({'signed_in': False}, 401), ({'admin': False}, 403),
            ({'superuser': False}, 403), ({'csrf': False}, 403),
        ]:
            with self.subTest(flags=flags):
                self.assertEqual(self.submit('christmas', **flags).status_code, status)
        self.assertFalse(site_icon.active_icon())

    def test_admin_navigation_survives_worker_without_new_url(self):
        request = self.factory.get('/admin/')
        request.user = SimpleNamespace(is_authenticated=True, is_superuser=True)
        template_context = {'request': request, 'web_user': self.owner}
        standard_url = site_icon.icon_url()
        self.assertIn('ql-logo.png', standard_url)
        self.assertEqual(self.submit('christmas').status_code, 302)
        custom_url = site_icon.icon_url()
        self.assertNotEqual(custom_url, standard_url)
        actual = render_to_string('questlog_web/admin.html', template_context)
        self.assertIn('href="/admin/site-icon/"', actual)
        # Keep the existing routes and simulate the older preloaded URL registry.
        def omit_new_route(entries):
            for entry in entries:
                if isinstance(entry, URLResolver):
                    yield URLResolver(entry.pattern, list(omit_new_route(entry.url_patterns)),
                                      entry.default_kwargs, entry.app_name, entry.namespace)
                elif entry.name not in {'questlog_web_admin_site_icon', 'questlog_web_site_icon'}:
                    yield entry

        fallback = ModuleType('site_icon_older_worker_urlconf')
        fallback.urlpatterns = list(omit_new_route(get_resolver().url_patterns))
        previous = get_urlconf()
        try:
            set_urlconf(fallback)
            fallback_page = render_to_string('questlog_web/admin.html', template_context)
            shared_page = render_to_string('questlog_web/base_web.html', template_context)
        finally:
            set_urlconf(previous)
        self.assertNotIn('href="/admin/site-icon/"', fallback_page)
        self.assertIn('Admin Panel', fallback_page)
        self.assertIn(f'rel="icon" type="image/png" href="{standard_url}"', shared_page)
        self.assertIn(f'src="{standard_url}" alt="QuestLog"', shared_page)
        self.assertNotIn(custom_url, shared_page)
        self.assertEqual(site_icon.icon_url(), custom_url)
