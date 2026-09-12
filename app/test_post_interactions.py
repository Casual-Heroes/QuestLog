from pathlib import Path
from types import SimpleNamespace

from django.test import SimpleTestCase

from app.questlog_web.views_social import _fair_recent_post_order


class FairFeedOrderingTests(SimpleTestCase):
    def test_each_author_gets_one_slot_before_repeat_posts(self):
        posts = [
            SimpleNamespace(id=1, author_id=10),
            SimpleNamespace(id=2, author_id=10),
            SimpleNamespace(id=3, author_id=20),
            SimpleNamespace(id=4, author_id=20),
            SimpleNamespace(id=5, author_id=30),
        ]

        first = _fair_recent_post_order(posts, 'rotation-seed')
        second = _fair_recent_post_order(posts, 'rotation-seed')

        self.assertEqual(
            [post.id for post in first],
            [post.id for post in second],
        )
        self.assertEqual(len({post.author_id for post in first[:3]}), 3)
        self.assertEqual({post.id for post in first}, {1, 2, 3, 4, 5})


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

    def test_for_you_feed_uses_stable_author_fair_rotation(self):
        self.assertIn(
            'def _fair_recent_post_order(posts, seed):',
            self.social_views,
        )
        self.assertIn(
            'recent_cutoff = now - (3 * 86400)',
            self.social_views,
        )
        self.assertIn(
            'backfill_cutoff = now - (14 * 86400)',
            self.social_views,
        )
        self.assertIn(
            "rotation = now // (6 * 3600)",
            self.social_views,
        )
        self.assertIn(
            'pinned_posts = query.filter(',
            self.social_views,
        )
        self.assertIn(
            'WebPost.is_pinned.is_(None)',
            self.social_views,
        )
        self.assertIn(
            'ordered_posts = list(pinned_posts)',
            self.social_views,
        )
        self.assertNotIn('personalized_rank = case(', self.social_views)

    def test_following_feed_keeps_pinned_posts_first(self):
        self.assertIn(
            'posts = query.order_by(WebPost.is_pinned.desc(), '
            'WebPost.created_at.desc())',
            self.social_views,
        )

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
