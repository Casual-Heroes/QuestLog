import inspect
from pathlib import Path

from django.test import SimpleTestCase
from django.urls import resolve, reverse

from app.questlog_web import views_pages


class SoulsLikeBuildCommunityTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        root = Path(__file__).resolve().parent
        cls.builder_template = (
            root
            / 'questlog_web'
            / 'templates'
            / 'questlog_web'
            / 'soulslike_builder.html'
        ).read_text(encoding='utf-8')
        cls.browse_template = (
            root
            / 'questlog_web'
            / 'templates'
            / 'questlog_web'
            / 'soulslike_builds_browse.html'
        ).read_text(encoding='utf-8')
        cls.schema_command = (
            root
            / 'management'
            / 'commands'
            / 'ensure_soulslike_build_community.py'
        ).read_text(encoding='utf-8')

    def test_public_community_routes_resolve_before_build_detail(self):
        routes = (
            (
                'api_sl_build_community',
                {'share_token': 'public-token'},
                views_pages.api_sl_build_community,
            ),
            (
                'api_sl_build_vote',
                {'share_token': 'public-token'},
                views_pages.api_sl_build_vote,
            ),
            (
                'api_sl_build_comment',
                {'share_token': 'public-token'},
                views_pages.api_sl_build_comment,
            ),
            (
                'api_sl_build_comment_delete',
                {'comment_id': 42},
                views_pages.api_sl_build_comment_delete,
            ),
        )
        for route_name, kwargs, expected_view in routes:
            path = reverse(route_name, kwargs=kwargs)
            self.assertIs(resolve(path).func, expected_view)

    def test_vote_storage_enforces_one_vote_per_member_and_build(self):
        self.assertIn(
            'UNIQUE KEY uq_sl_build_vote (game, build_id, user_id)',
            self.schema_command,
        )
        self.assertIn('CREATE TABLE IF NOT EXISTS sl_build_comments', self.schema_command)

    def test_comment_storage_matches_the_installed_legacy_schema(self):
        self.assertIn('user_id INT NOT NULL', self.schema_command)
        self.assertIn('comment TEXT NOT NULL', self.schema_command)
        self.assertIn('image_url VARCHAR(500) NULL', self.schema_command)
        self.assertIn('gif_url VARCHAR(500) NULL', self.schema_command)
        self.assertIn('updated_at BIGINT NULL', self.schema_command)
        self.assertIn("inspect(connection).get_columns('sl_build_comments')", self.schema_command)
        read_source = inspect.getsource(views_pages.api_sl_build_community)
        write_source = inspect.getsource(views_pages.api_sl_build_comment)
        self.assertIn('c.comment AS body', read_source)
        self.assertIn('c.user_id AS author_id', read_source)
        self.assertIn('(game, build_id, user_id, comment, image_url, gif_url,', write_source)

    def test_build_page_exposes_voting_and_discussion(self):
        self.assertIn('id="build-community"', self.builder_template)
        self.assertIn('data-builder-action="community-vote"', self.builder_template)
        self.assertIn('data-builder-action="community-comment"', self.builder_template)
        self.assertIn('data-builder-action="community-comment-edit"', self.builder_template)
        self.assertIn('data-builder-action="community-toggle-gif"', self.builder_template)
        self.assertIn('data-builder-action="community-toggle-emoji"', self.builder_template)
        self.assertIn('data-builder-change="community-image"', self.builder_template)
        self.assertIn('function loadBuildCommunity', self.builder_template)
        self.assertIn('function saveBuildCommunityCommentEdit', self.builder_template)
        self.assertIn('comment.can_delete', self.builder_template)

    def test_community_cards_expose_vote_and_comment_totals(self):
        self.assertIn('data-build-vote="1"', self.browse_template)
        self.assertIn('data-build-vote="-1"', self.browse_template)
        self.assertIn('build.comment_count', self.browse_template)
        self.assertIn('function castBuildVote', self.browse_template)

    def test_comment_write_endpoint_sanitizes_and_limits_text(self):
        source = inspect.getsource(views_pages.api_sl_build_comment)
        self.assertIn('sanitize_text', source)
        self.assertIn('[:2000]', source)
        self.assertIn('_sl_build_comment_media', source)

    def test_comment_edit_is_author_only_and_media_is_validated(self):
        source = inspect.getsource(views_pages.api_sl_build_comment_delete)
        media_source = inspect.getsource(views_pages._sl_build_comment_media)
        self.assertIn("@require_http_methods(['PUT', 'DELETE'])", source)
        self.assertIn('Only the author may edit this comment', source)
        self.assertIn('_is_valid_giphy_url', media_source)
        self.assertIn("parsed.path.startswith('/media/uploads/')", media_source)

    def test_comment_media_accepts_only_questlog_uploads_or_giphy(self):
        self.assertEqual(
            views_pages._sl_build_comment_media({
                'image_url': '/media/uploads/posts/example.webp',
            }),
            ('/media/uploads/posts/example.webp', ''),
        )
        self.assertEqual(
            views_pages._sl_build_comment_media({
                'gif_url': 'https://media.giphy.com/media/example/giphy.gif',
            }),
            ('', 'https://media.giphy.com/media/example/giphy.gif'),
        )
        with self.assertRaisesRegex(ValueError, 'Invalid image source'):
            views_pages._sl_build_comment_media({
                'image_url': 'https://example.com/untrusted.webp',
            })
        with self.assertRaisesRegex(ValueError, 'Invalid GIF source'):
            views_pages._sl_build_comment_media({
                'gif_url': 'https://example.com/untrusted.gif',
            })
        with self.assertRaisesRegex(ValueError, 'either an image or a GIF'):
            views_pages._sl_build_comment_media({
                'image_url': '/media/uploads/posts/example.webp',
                'gif_url': 'https://media.giphy.com/media/example/giphy.gif',
            })

    def test_public_read_and_verified_write_boundaries(self):
        read_source = inspect.getsource(views_pages.api_sl_build_community)
        vote_source = inspect.getsource(views_pages.api_sl_build_vote)
        comment_source = inspect.getsource(views_pages.api_sl_build_comment)
        self.assertNotIn('@web_verified_required', read_source)
        self.assertIn('@web_verified_required', vote_source)
        self.assertIn('@web_verified_required', comment_source)
