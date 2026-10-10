import tempfile
from io import BytesIO
from types import SimpleNamespace

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, override_settings
from PIL import Image

from casualsite.settings import get_client_ip as ratelimit_client_ip
from app.questlog_web.helpers import get_client_ip, process_uploaded_image
from app.questlog_web.listener_credentials import hash_listener_secret


class SecurityHardeningTests(SimpleTestCase):
    def test_spoofed_forwarding_headers_do_not_select_client_ip(self):
        request = SimpleNamespace(META={
            "REMOTE_ADDR": "203.0.113.20",
            "HTTP_X_REAL_IP": "192.0.2.15",
            "HTTP_X_QUESTLOG_CLIENT_IP": "198.51.100.42",
            "HTTP_CF_CONNECTING_IP": "127.0.0.1",
            "HTTP_X_FORWARDED_FOR": "10.0.0.1",
        })
        self.assertEqual(get_client_ip(request), "192.0.2.15")
        self.assertEqual(ratelimit_client_ip(None, request), "192.0.2.15")

    def test_listener_secret_is_stored_as_one_way_fixed_width_digest(self):
        digest = hash_listener_secret("ql_example-secret")
        self.assertEqual(len(digest), 64)
        self.assertNotIn("example-secret", digest)

    def _gif_upload(self, frame_count):
        frames = [
            Image.new("P", (2, 2), color=index % 2)
            for index in range(frame_count)
        ]
        payload = BytesIO()
        frames[0].save(
            payload, format="GIF", save_all=True, append_images=frames[1:],
            duration=20, loop=0, optimize=False,
        )
        return SimpleUploadedFile(
            "animation.gif", payload.getvalue(), content_type="image/gif",
        )

    def test_small_animated_gif_still_uploads(self):
        with tempfile.TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root, MEDIA_URL="/media/"):
                result = process_uploaded_image(self._gif_upload(3))
        self.assertTrue(result["image_url"].endswith(".gif"))

    def test_excessive_animated_gif_frame_count_is_rejected(self):
        with tempfile.TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root, MEDIA_URL="/media/"):
                with self.assertRaisesRegex(ValueError, "too many frames"):
                    process_uploaded_image(self._gif_upload(501))
