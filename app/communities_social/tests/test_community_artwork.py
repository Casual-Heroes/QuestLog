import shutil
import subprocess
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import skipUnless
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import RequestFactory, SimpleTestCase
from PIL import Image
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.questlog_web import views_uploads
from app.questlog_web.models import PlatformType, WebCommunity, WebUser


class CommunityArtworkTests(SimpleTestCase):
    @skipUnless(shutil.which('node'), 'Node.js is required to check the settings save handler')
    def test_artwork_uploads_report_independent_outcomes(self):
        script = Path(__file__).with_name('community_artwork_save.cjs')
        template = script.parents[1] / 'templates' / 'questlog_web' / 'communities.html'
        result = subprocess.run(
            ['node', str(script), str(template)],
            capture_output=True, text=True, timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_non_owner_cannot_replace_community_artwork(self):
        for field in ('icon', 'banner'):
            with self.subTest(field=field):
                endpoint = getattr(views_uploads, f'api_upload_community_{field}')
                url = f'/api/upload/community/42/{field}/'
                request = RequestFactory().post(
                    url, {'image': SimpleUploadedFile('fixture.png', b'fixture', 'image/png')},
                )
                with patch('app.questlog_web.helpers.get_web_user', return_value=SimpleNamespace(id=7)), \
                        patch.object(views_uploads, 'get_db_session') as session, \
                        patch.object(views_uploads, 'process_uploaded_image') as process_image:
                    query = session.return_value.__enter__.return_value.query
                    query.return_value.filter_by.return_value.first.return_value = SimpleNamespace(owner_id=8)
                    self.assertEqual(endpoint(request, 42).status_code, 403)
                    process_image.assert_not_called()
                    session.return_value.__enter__.return_value.commit.assert_not_called()

    def test_owner_can_save_banner_after_icon_rejection(self):
        engine = create_engine('sqlite://')
        self.addCleanup(engine.dispose)
        WebCommunity.metadata.create_all(engine, tables=[WebUser.__table__, WebCommunity.__table__])
        with Session(engine) as db:
            db.add(WebCommunity(
                id=42, owner_id=7, name='Fixture hub', platform=PlatformType.DISCORD,
                created_at=1, updated_at=1, icon_url='/media/prior-icon.webp',
                banner_url='/media/prior-banner.webp',
            ))
            db.commit()

        factory = RequestFactory()
        icon_request = factory.post('/api/upload/community/42/icon/', {
            'image': SimpleUploadedFile('icon.png', b'x' * (2 * 1024 * 1024 + 1), 'image/png'),
        })
        png = BytesIO()
        Image.new('RGB', (16, 8)).save(png, format='PNG')
        banner_request = factory.post('/api/upload/community/42/banner/', {
            'image': SimpleUploadedFile('banner.png', png.getvalue(), 'image/png'),
        })
        with TemporaryDirectory() as media_root, self.settings(MEDIA_ROOT=media_root, MEDIA_URL='/media/'), \
                patch('app.questlog_web.helpers.get_web_user', return_value=SimpleNamespace(id=7)), \
                patch.object(views_uploads, 'get_db_session', lambda: Session(engine)):
            self.assertEqual(views_uploads.api_upload_community_icon(icon_request, 42).status_code, 400)
            self.assertEqual(views_uploads.api_upload_community_banner(banner_request, 42).status_code, 200)
            with Session(engine) as reopened:
                hub = reopened.get(WebCommunity, 42)
                self.assertEqual(hub.icon_url, '/media/prior-icon.webp')
                banner_path = Path(media_root) / hub.banner_url.removeprefix('/media/')
                self.assertTrue(banner_path.is_file())
                self.assertEqual(banner_path.parent.parent.parent.name, 'community_banners')
