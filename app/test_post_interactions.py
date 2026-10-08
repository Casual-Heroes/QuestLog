from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase

from app.questlog_web.views_social import (
    _chronological_post_order,
    _community_feed_excerpt,
    _community_feed_links,
    _serialize_community_feed_post,
)


class FeedOrderingTests(SimpleTestCase):
    def test_regular_and_community_posts_share_newest_first_order(self):
        posts = [
            SimpleNamespace(id=1, author_id=10, created_at=100),
            SimpleNamespace(id=2, author_id=20, created_at=86400),
            SimpleNamespace(id=3, author_id=30, created_at=200),
        ]

        ordered = _chronological_post_order(posts)

        self.assertEqual([post.id for post in ordered], [2, 3, 1])

    def test_community_excerpt_is_short_but_links_use_full_post(self):
        content = (
            ('A long community update with useful details. ' * 15)
            + ' https://example.com/full-update'
        )

        excerpt, truncated = _community_feed_excerpt(content)
        links = _community_feed_links(content)

        self.assertTrue(truncated)
        self.assertLessEqual(len(excerpt), 361)
        self.assertNotIn('example.com', excerpt)
        self.assertEqual(links, ['https://example.com/full-update'])

    @patch(
        'app.questlog_web.views_social.serialize_user_brief',
        return_value={'id': 7, 'username': 'ryven', 'display_name': 'Ryven'},
    )
    def test_community_wall_post_is_adapted_for_the_feed(self, _serialize):
        post = SimpleNamespace(
            id=44,
            author_id=7,
            author=SimpleNamespace(id=7),
            content=(
                'Watch our update https://www.youtube.com/watch?v=dQw4w9WgXcQ '
                + ('more details ' * 40)
            ),
            media_type='image',
            media_url='/media/uploads/first.webp',
            game_tag_name='HELLDIVERS 2',
            game_tag_steam_id=553850,
            like_count=3,
            reply_count=2,
            created_at=100,
            updated_at=101,
        )
        community = SimpleNamespace(
            id=13,
            name='13th Heavy Infantry Division',
            icon_url='/media/community.webp',
        )
        image_map = {44: [{
            'id': 1,
            'image_url': '/media/uploads/first.webp',
            'thumbnail_url': '/media/uploads/first-thumb.webp',
            'sort_order': 0,
            'width': 1200,
            'height': 800,
        }]}

        data = _serialize_community_feed_post(
            post,
            community,
            current_user_id=8,
            image_map=image_map,
            following_ids=frozenset({7}),
        )

        self.assertEqual(data['source_type'], 'community_wall')
        self.assertEqual(
            data['wall_url'],
            '/communities/13th-heavy-infantry-division/#post-44',
        )
        self.assertEqual(
            data['community']['overview_url'],
            '/communities/13th-heavy-infantry-division/',
        )
        self.assertEqual(
            data['community']['url'],
            '/communities/13th-heavy-infantry-division/',
        )
        self.assertNotEqual(
            data['community']['overview_url'],
            data['wall_url'],
        )
        self.assertEqual(data['embed_platform'], 'youtube')
        self.assertEqual(data['embed_id'], 'dQw4w9WgXcQ')
        self.assertTrue(data['excerpt_truncated'])
        self.assertEqual(data['images'], image_map[44])
        self.assertTrue(data['author']['_following'])


class PostInteractionTemplateTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        template_root = (
            Path(__file__).resolve().parent
            / 'questlog_web'
            / 'templates'
            / 'questlog_web'
        )
        cls.template = (
            template_root
            / 'partials'
            / 'post_card.html'
        ).read_text(encoding='utf-8')
        cls.base_template = (
            template_root
            / 'base_web.html'
        ).read_text(encoding='utf-8')
        cls.social_views = (
            Path(__file__).resolve().parent
            / 'questlog_web'
            / 'views_social.py'
        ).read_text(encoding='utf-8')
        cls.post_detail_template = (
            template_root
            / 'post_detail.html'
        ).read_text(encoding='utf-8')
        cls.feed_template = (
            template_root
            / 'feed.html'
        ).read_text(encoding='utf-8')
        cls.csp_bindings = (
            Path(__file__).resolve().parent
            / 'questlog_web'
            / 'static'
            / 'questlog_web'
            / 'csp_event_bindings.js'
        ).read_text(encoding='utf-8')

    def test_selecting_post_text_does_not_open_the_permalink(self):
        self.assertIn(
            'if (selection && !selection.isCollapsed '
            '&& selection.toString().trim()) return;',
            self.template,
        )
        self.assertIn(
            'if (window.location.pathname === postPath) return;',
            self.template,
        )

    def test_post_permalink_and_share_url_use_root_relative_path(self):
        self.assertIn(
            'const postPath = '
            '`/post/${encodeURIComponent(String(slug))}/`;',
            self.template,
        )
        self.assertIn(
            'const postPath = '
            '`/post/${encodeURIComponent(String(publicId))}/`;',
            self.template,
        )
        self.assertIn(
            'const shareUrl = new URL(postPath, location.origin).href;',
            self.template,
        )
        self.assertNotIn(
            '`${location.origin}post/${publicId}/`',
            self.template,
        )

    def test_masked_links_are_supported_by_shared_post_formatter(self):
        self.assertIn(
            r'\[([^\]\n]{1,120})\]\((https?:\/\/',
            self.base_template,
        )
        self.assertIn('const maskedLinks = [];', self.base_template)
        self.assertIn(
            'rel="noopener noreferrer nofollow ugc"',
            self.base_template,
        )
        self.assertIn(
            "return '\\uE000' + index + '\\uE001';",
            self.base_template,
        )
        self.assertIn(
            'return maskedLinks[Number(index)] || match;',
            self.base_template,
        )

    def test_pasting_url_over_selected_text_creates_masked_link(self):
        self.assertIn(
            "document.addEventListener('paste', function(event)",
            self.base_template,
        )
        self.assertIn(
            "if (!(textarea instanceof HTMLTextAreaElement)) return;",
            self.base_template,
        )
        self.assertIn(
            "if (url.protocol !== 'http:' && "
            "url.protocol !== 'https:') return;",
            self.base_template,
        )
        self.assertIn(
            "'[' + label + '](' + url.href + ')'",
            self.base_template,
        )
        self.assertIn(
            "textarea.dispatchEvent(new Event('input', {bubbles: true}));",
            self.base_template,
        )

    def test_post_edit_save_is_guarded_against_duplicate_requests(self):
        self.assertIn('if (state.saving) return;', self.template)
        self.assertIn('state.saving = true;', self.template)
        self.assertIn('state.saving = false;', self.template)
        self.assertIn(
            'button[data-csp-click="savePostEdit(${postId})"]',
            self.template,
        )

    def test_post_edit_rejects_html_errors_before_parsing_json(self):
        self.assertIn(
            "if (!responseType.includes('application/json'))",
            self.template,
        )
        self.assertIn(
            'The server could not save this edit (HTTP ${response.status}).',
            self.template,
        )
        self.assertIn(
            'if (!response.ok || !payload.success)',
            self.template,
        )

    def test_post_edit_uses_shared_timestamp_formatter(self):
        self.assertIn('function postTimeAgo(timestamp)', self.template)
        self.assertIn(
            'edited ${postTimeAgo(post.edited_at)}',
            self.template,
        )
        self.assertNotIn(
            'edited ${timeAgo(post.edited_at)}',
            self.template,
        )

    def test_post_detail_back_control_is_csp_safe(self):
        self.assertNotIn('javascript:history.back()', self.post_detail_template)
        self.assertIn('data-history-back', self.post_detail_template)
        self.assertIn(
            'data-history-back-fallback="/feed/"',
            self.post_detail_template,
        )
        self.assertIn(
            "historyBackButton.dataset.historyBackFallback || '/feed/'",
            self.csp_bindings,
        )

    def test_for_you_feed_pages_the_complete_regular_and_community_archive(self):
        self.assertIn(
            'def _chronological_post_order(posts):',
            self.social_views,
        )
        self.assertNotIn('backfill_cutoff = now - (14 * 86400)', self.social_views)
        self.assertIn('candidate_limit = offset + per_page', self.social_views)
        self.assertIn('posts = combined[offset:offset + per_page]', self.social_views)
        self.assertNotIn('_fair_recent_post_order', self.social_views)
        self.assertNotIn('personalized_rank = case(', self.social_views)

    def test_feed_continues_loading_as_the_reader_scrolls(self):
        feed = (
            Path(__file__).resolve().parent
            / 'questlog_web/templates/questlog_web/feed.html'
        ).read_text(encoding='utf-8')
        self.assertIn('function setupFeedInfiniteScroll()', feed)
        self.assertIn("new IntersectionObserver(entries =>", feed)
        self.assertIn("{rootMargin: '600px 0px'}", feed)
        self.assertIn('if (feedLoading || !hasMore) return;', feed)
        self.assertIn("responseType.includes('application/json')", feed)

    def test_following_feed_keeps_pinned_posts_first(self):
        self.assertIn(
            'WebPost.is_pinned.desc(),',
            self.social_views,
        )

    def test_feed_includes_discoverable_community_wall_posts(self):
        self.assertIn(
            'def _visible_community_feed_query(',
            self.social_views,
        )
        self.assertIn(
            'WebCommunity.allow_discovery == True',
            self.social_views,
        )
        self.assertIn(
            'WebCommunityPost.parent_id == None',
            self.social_views,
        )
        self.assertIn(
            "'source_type': 'community_wall'",
            self.social_views,
        )
        self.assertIn(
            "if (post.source_type === 'community_wall')",
            self.template,
        )
        self.assertIn('posted in', self.template)
        self.assertIn('View on community wall', self.template)
        self.assertIn('Read the full post', self.template)
        self.assertIn(
            'community.overview_url || community.url',
            self.template,
        )
        self.assertIn('href="${communityUrl}"', self.template)
        self.assertIn('href="${wallUrl}"', self.template)

    def test_feed_composer_uses_direct_picker_listeners(self):
        self.assertIn(
            "['feed-gif-picker-button', toggleGifPicker]",
            self.feed_template,
        )
        self.assertIn(
            "gifSearch.addEventListener('input'",
            self.feed_template,
        )
        self.assertIn(
            "gameSearch.addEventListener('input'",
            self.feed_template,
        )
        self.assertIn(
            "imageInput.addEventListener('change'",
            self.feed_template,
        )
        self.assertNotIn(
            "!e.target.closest('[onclick*=\"toggle\"]')",
            self.feed_template,
        )
        self.assertIn(
            "['emoji-picker', 'feed-emoji-picker-button']",
            self.feed_template,
        )

    def test_existing_game_tag_is_not_resubmitted_as_a_new_igdb_tag(self):
        self.assertIn('state.gameTagChanged = false;', self.template)
        self.assertIn(
            'if (state.gameTagChanged && state.gameTag)',
            self.template,
        )
        self.assertIn('state.gameTagChanged = true;', self.template)

    def test_unchanged_put_is_an_idempotent_success(self):
        self.assertIn(
            "if not content_changed and not game_tag_changed:",
            self.social_views,
        )
        self.assertIn("'unchanged': True", self.social_views)
        self.assertNotIn(
            "return JsonResponse({'error': 'No changes made'}, status=400)",
            self.social_views,
        )
