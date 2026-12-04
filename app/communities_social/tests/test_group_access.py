import json
from contextlib import contextmanager
from hashlib import sha256
from inspect import unwrap
from types import SimpleNamespace
from unittest.mock import patch

from django.test import Client, RequestFactory, SimpleTestCase
from django.urls import reverse
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.communities_social import group_access as access, group_alerts, views_group_access as views, views_social
from app.communities_social.gamer_hubs import GamerHub, GamerHubSlug
from app.discovery_library import views_discovery
from app.fluxer_guild.models import WebFluxerLfgGroup
from app.questlog_web.models import (
    PlatformType, WebCommunity, WebCommunityEvent, WebCommunityEventRSVP,
    WebComment, WebCommunityMember, WebNotification, WebPost, WebUser, WebUserBlock,
)


class GroupAccessTests(SimpleTestCase):
    now = 10_000_000

    def setUp(self):
        self.engine = create_engine('sqlite://')
        self.addCleanup(self.engine.dispose)
        models = (WebUser, WebCommunity, WebCommunityMember, WebNotification, WebUserBlock,
                  GamerHub, GamerHubSlug, WebCommunityEvent, WebCommunityEventRSVP,
                  WebComment, WebPost, WebFluxerLfgGroup, *access.SCHEMA)
        WebUser.metadata.create_all(self.engine, tables=[model.__table__ for model in models])
        with self.db() as db:
            db.add_all([WebUser(id=id_, username=name, email_verified=True, created_at=1, updated_at=1)
                        for id_, name in enumerate(('owner', 'recruiter', 'guest', 'officer', 'other'), 1)])
            db.add_all([
                WebCommunity(id=10, name='Community', owner_id=1, platform=PlatformType.FLUXER,
                             platform_id='10', community_group_id=10, is_primary=True,
                             allow_joins=True, allow_discovery=True, created_at=1, updated_at=1),
                WebCommunity(id=11, name='Community', owner_id=1, platform=PlatformType.DISCORD,
                             platform_id='11', community_group_id=10, allow_joins=True, created_at=1, updated_at=1),
                WebCommunity(id=20, name='Hub', owner_id=1, platform=PlatformType.OTHER,
                             allow_joins=True, created_at=1, updated_at=1),
            ])
            db.add(GamerHub(community_id=20, parent_id=10, game='ffxiv', kind='guild'))
            db.add_all([
                WebCommunityMember(community_id=20, user_id=2, role='recruiter', joined_at=1),
                WebCommunityMember(community_id=20, user_id=4, role='officer', joined_at=1),
                WebCommunityMember(community_id=11, user_id=5, role='moderator', joined_at=1),
            ])

    @contextmanager
    def db(self):
        with Session(self.engine) as db:
            yield db
            db.commit()

    def group(self, db, group=20):
        return access.group_rows(db, db.get(WebCommunity, group), lock=True)

    def send(self, db, sender=2, recipient=3, group=20, now=None):
        group_id, primary, rows = self.group(db, group)
        return access.issue(db, group_id, primary, rows, db.get(WebUser, sender),
                            db.get(access.GroupPolicy, group_id),
                            db.get(WebUser, recipient) if recipient else None, now=now or self.now)

    def reply(self, db, invite, recipient=3, action='accept', now=None):
        group_id, primary, rows = self.group(db, invite.group_id)
        return access.respond(db, invite, group_id, primary, rows, db.get(WebUser, recipient),
                              db.get(access.GroupPolicy, group_id), action, now or self.now)

    def test_only_scoped_roles_can_invite_and_legacy_role_is_preserved(self):
        with self.db() as db:
            for group, sender in ((10, 2), (11, 2), (11, 5), (20, 4), (20, 5)):
                with self.subTest(group=group, sender=sender), self.assertRaises(access.AccessError):
                    self.send(db, group=group, sender=sender)
            db.add(access.GroupPolicy(group_id=20, officer_invites=True))
            self.send(db, sender=4)
            self.assertEqual(db.query(WebCommunityMember).filter_by(user_id=5).one().role, 'moderator')

    def test_notification_targets_resolve_to_existing_post_and_group_routes(self):
        with self.db() as db:
            db.add(WebPost(id=11, public_id='samplepost', author_id=2, created_at=self.now, updated_at=self.now))
            db.add(WebComment(
                id=12, post_id=11, author_id=2, content='Example', created_at=self.now, updated_at=self.now,
            ))
            db.add(WebFluxerLfgGroup(id=13, guild_id='77', game_name='Example', created_at=self.now))
            db.add_all(WebNotification(
                user_id=3, actor_id=2, notification_type='mention', target_type=target,
                target_id=id_, created_at=self.now,
            ) for target, id_ in [('post', 11), ('comment', 12), ('fluxer_lfg_group', 13)])
        request = RequestFactory().get('/api/notifications/')
        request.web_user = SimpleNamespace(id=3)
        with patch.object(views_social, 'get_db_session', self.db):
            data = json.loads(unwrap(views_social.api_notifications)(request).content)
        post_url = reverse('questlog_web_post_detail', args=['samplepost'])
        self.assertEqual({row['target_type']: row['target_url'] for row in data['notifications']}, {
            'post': post_url,
            'comment': post_url,
            'fluxer_lfg_group': reverse('questlog_web_fluxer_member_lfg_browse', args=['77']) + '?group=13',
        })

    def test_mention_search_keeps_prefix_order_and_account_filters(self):
        with self.db() as db:
            db.get(WebUser, 1).display_name = "Captain O'Neil"
            db.get(WebUser, 2).display_name = "Captain O'Neill"
            db.get(WebUser, 2).is_banned = True
            db.get(WebUser, 3).display_name = "Captain O'Neil III"
            db.get(WebUser, 3).email_verified = False
            db.get(WebUser, 4).display_name = "Captain O'Neil IV"
            db.get(WebUser, 4).is_disabled = True
        with patch.object(views_discovery, 'get_db_session', self.db):
            request = RequestFactory().get('/api/mentions/', {'q': "Captain O'Neil"})
            data = json.loads(unwrap(views_discovery.api_mention_search)(request).content)
        self.assertEqual([row['username'] for row in data['users']], ['owner'])


    def test_members_list_applies_profile_visibility_after_each_change(self):
        with patch.object(views_discovery, 'get_db_session', self.db):
            for hidden in (True, False, True):
                with self.subTest(hidden=hidden):
                    with self.db() as db:
                        db.get(WebUser, 2).is_hidden = hidden

                    request = RequestFactory().get('/communities/20/')
                    response = unwrap(views_discovery.api_community_members_list)(request, 20)
                    self.assertEqual(response.status_code, 200)
                    roster = json.loads(response.content)
                    expected = {'owner', 'officer'} if hidden else {'owner', 'officer', 'recruiter'}
                    self.assertEqual({member['username'] for member in roster['members']}, expected)
                    self.assertEqual(roster['total'], len(expected))

    def test_targeted_invite_is_single_pending_and_accepts_only_its_recipient(self):
        with self.db() as db:
            self.send(db)
            with self.assertRaises(access.AccessError):
                self.send(db, sender=1)
            invite = db.query(access.GroupInvite).one()
            self.assertEqual(db.query(WebNotification).one().user_id, 3)
            with self.assertRaises(access.AccessError):
                self.reply(db, invite, recipient=5)
            self.reply(db, invite)
            with self.assertRaises(access.AccessError):
                self.reply(db, invite)
            self.assertEqual(invite.state, 'accepted')
            row = db.query(WebCommunityMember).filter_by(user_id=3).one()
            self.assertEqual((row.community_id, row.role), (20, 'member'))
            self.assertEqual(db.query(access.GroupAudit).count(), 2)

    def test_closed_group_acceptance_queues_owner_approval(self):
        with self.db() as db:
            self.send(db, sender=1, group=11)
            invite = db.query(access.GroupInvite).one()
            self.reply(db, invite)
            self.assertEqual((invite.group_id, invite.state), (10, 'requested'))
            self.assertFalse(db.query(WebCommunityMember).filter_by(user_id=3).first())
            group_id, primary, rows = self.group(db, 11)
            with self.assertRaises(access.AccessError):
                views.invite_action(db, group_id, primary, rows, db.get(WebUser, 2), None,
                                    {'invite_id': str(invite.id)}, 'approve', False, self.now)
            views.invite_action(db, group_id, primary, rows, db.get(WebUser, 1), None,
                                {'invite_id': str(invite.id)}, 'approve', True, self.now)
            self.assertEqual(db.query(WebCommunityMember).filter_by(user_id=3).one().community_id, 10)

    def test_links_store_digest_and_expire_and_are_single_use(self):
        with self.db() as db:
            code = self.send(db, recipient=None)
            invite = db.query(access.GroupInvite).one()
            self.assertEqual(invite.code_digest, sha256(code.encode()).hexdigest())
            self.assertNotEqual(invite.code_digest, code)
            with self.assertRaises(access.AccessError):
                self.reply(db, invite, now=invite.expires_at)
            self.reply(db, invite)
            with self.assertRaises(access.AccessError):
                self.reply(db, invite, recipient=5)

    def test_block_mute_pause_and_limit(self):
        with self.db() as db:
            block = WebUserBlock(blocker_id=3, blocked_id=2, created_at=1)
            db.add(block)
            with self.assertRaises(access.AccessError):
                self.send(db)
            db.delete(block)
            restriction = access.user_policy(db, 20, 3, create=True)
            restriction.muted = True
            with self.assertRaises(access.AccessError):
                self.send(db)
            restriction.muted = False
            self.send(db)
            invite = db.query(access.GroupInvite).one()
            access.user_policy(db, 20, 2, create=True).sender_paused = True
            with self.assertRaises(access.AccessError):
                self.reply(db, invite)
            access.user_policy(db, 20, 2).sender_paused = False
            for _ in range(access.SENDER_DAILY_LIMIT - 1):
                self.send(db, recipient=None)
            with self.assertRaises(access.AccessError) as err:
                self.send(db, recipient=None)
            self.assertEqual(err.exception.status, 429)

    def test_role_labels_rename_preserves_group_and_owner(self):
        with self.db() as db:
            group_id, primary, rows = self.group(db, 11)
            views.edit_settings(db, group_id, primary, rows, 1, None, {
                'name': 'Renamed', 'owner_label': 'Guildmaster', 'officer_label': 'Lead',
                'recruiter_label': 'Quartermaster', 'member_label': 'Player', 'join_rule': 'approval',
            }, is_admin=False, now=self.now)
            self.assertEqual({(row.name, row.owner_id) for row in rows}, {('Renamed', 1)})
            self.assertEqual(db.get(access.GroupPolicy, 10).recruiter_label, 'Quartermaster')
            with self.assertRaises(access.AccessError):
                views.manage_member(db, group_id, primary, rows, 1, 'remove_member',
                                    {'username': 'owner'}, is_admin=False, now=self.now)

    def test_admin_can_pause_owner_as_sender_without_removing_ownership(self):
        with self.db() as db:
            self.send(db, sender=1, group=10, recipient=None)
            self.send(db, sender=1, group=20, recipient=None)
            group_id, primary, rows = self.group(db, 20)
            with self.assertRaises(access.AccessError):
                views.manage_member(db, group_id, primary, rows, 1, 'pause_sender',
                                    {'username': 'owner'}, is_admin=False, now=self.now)
            for _ in range(2):
                views.manage_member(db, group_id, primary, rows, 5, 'pause_sender',
                                    {'username': 'owner'}, is_admin=True, now=self.now)
            self.assertTrue(access.user_policy(db, 20, 1).sender_paused)
            self.assertEqual(access.group_role(db, primary, rows, 1), 'owner')
            self.assertEqual({i.group_id: i.state for i in db.query(access.GroupInvite)},
                             {10: 'pending', 20: 'revoked'})

    def test_audit_renders_usernames_only_for_the_site_admin_and_current_group(self):
        from django.template.loader import render_to_string

        with self.db() as db:
            access.audit(db, 20, 2, 'invite_sent', 3, now=self.now)
            access.audit(db, 20, 1, 'owner_settings', now=self.now)
            access.audit(db, 20, 91, 'member_removed', 92, now=self.now)
            access.audit(db, 10, 5, 'group_paused', now=self.now)
            db.get(WebUser, 2).username = 'Recruiter <North>'
            group_id, primary, rows = self.group(db)
            viewer = db.get(WebUser, 1)
            for is_admin in (True, False):
                with self.subTest(is_admin=is_admin):
                    context = views.group_context(
                        db, group_id, primary, rows, viewer, 'owner', None, None,
                        True, is_admin, self.now,
                    )
                    if not is_admin:
                        self.assertEqual(context['audit'], [])
                        continue
                    self.assertEqual(
                        [(row['event'], row['actor'], row['target']) for row in context['audit']],
                        [
                            ('member_removed', 'Unavailable account (ID 91)', 'Unavailable account (ID 92)'),
                            ('owner_settings', 'owner', None),
                            ('invite_sent', 'Recruiter <North>', 'guest'),
                        ],
                    )
                    html = render_to_string('questlog_web/group_access.html', context)
                    self.assertIn('By <strong>Recruiter &lt;North&gt;</strong>', html)
                    self.assertIn('Player <strong>guest</strong>', html)
                    self.assertNotIn('Actor 2', html)

    def test_share_link_http_preview_is_read_only_and_acceptance_is_single_use(self):
        from django.http import HttpResponse

        with self.db() as db:
            code = self.send(db, recipient=None)
            guest = db.get(WebUser, 3)
            db.expunge(guest)
        redeem_url = reverse('group_invite_redeem')
        client = Client(enforce_csrf_checks=True)
        client.cookies['csrftoken'] = 'A' * 32
        with (patch.object(views, 'get_db_session', self.db),
              patch('app.questlog_web.helpers.get_web_user', return_value=guest),
              patch.object(views, 'time', return_value=self.now),
              patch.object(views, 'render', return_value=HttpResponse()) as render,
              patch.object(views.messages, 'success')):
            headers = {'secure': True, 'HTTP_ORIGIN': 'https://testserver'}
            def submit(action):
                return client.post(redeem_url, {'code': code, 'action': action,
                                               'csrfmiddlewaretoken': 'A' * 32}, **headers)

            preview = submit('preview')
            self.assertEqual(preview['Referrer-Policy'], 'same-origin')
            self.assertIn('no-store', preview['Cache-Control'])
            self.assertEqual(render.call_args.args[2]['parent_name'], 'Community')
            with self.db() as db:
                self.assertIsNone(db.query(WebCommunityMember).filter_by(user_id=3).first())
            self.assertRedirects(submit('accept'), reverse('group_access', args=[20]),
                                 fetch_redirect_response=False)
            with self.db() as db:
                self.assertEqual(db.query(WebCommunityMember).filter_by(user_id=3).one().community_id, 20)
            submit('accept')
            self.assertEqual(render.call_args.kwargs['status'], 404)

    def test_mutations_enforce_csrf_at_routes(self):
        client = Client(enforce_csrf_checks=True)
        for name, args in (('group_access', [20]), ('admin_group_access', [20]), ('group_invite_redeem', [])):
            with self.subTest(name=name):
                self.assertEqual(client.post(reverse(name, args=args), {'action': 'send'}, secure=True).status_code, 403)

    def test_unavailable_schema_keeps_signed_in_context(self):
        from django.http import HttpResponse

        viewer = SimpleNamespace(id=1, email_verified=True)
        with (patch.object(views, 'get_db_session', self.db),
              patch.object(access, 'schema_ready', return_value=False),
              patch('app.questlog_web.helpers.get_web_user', return_value=viewer),
              patch.object(views, 'render', side_effect=lambda *args, **kwargs: HttpResponse(status=kwargs['status'])) as render):
            response = Client().get(reverse('group_access', args=[20]), secure=True)
        self.assertEqual(response.status_code, 503)
        self.assertIs(render.call_args.args[2]['web_user'], viewer)
        self.assertIn('no-store', response['Cache-Control'])

    def test_only_group_members_or_owner_can_open_composer_and_post(self):
        from app.discovery_library import views_discovery
        from app.lfg.lfg_service import can_create_community_group
        from app.questlog_web import views_pages

        factory = RequestFactory()
        with self.db() as db:
            hub, parent = db.get(WebCommunity, 20), db.get(WebCommunity, 10)
            for user_id, hub_allowed, parent_allowed in (
                (1, True, True), (2, True, False), (3, False, False), (5, False, True),
            ):
                actor = db.get(WebUser, user_id)
                self.assertEqual(can_create_community_group(db, actor, hub), hub_allowed)
                self.assertEqual(can_create_community_group(db, actor, parent), parent_allowed)
            self.assertFalse(can_create_community_group(db, None, hub))
        with (patch.object(views_pages, 'get_db_session', self.db),
              patch.object(views_discovery, 'get_db_session', self.db)):
            for user_id, is_admin in ((3, False), (3, True), (5, False)):
                actor = SimpleNamespace(id=user_id, is_admin=is_admin, email_verified=True,
                                        is_banned=False, is_disabled=False)
                membership = factory.get('/api/communities/20/membership/')
                membership.web_user = actor
                payload = json.loads(unwrap(views_discovery.api_community_membership)(membership, 20).content)
                self.assertFalse(payload['can_create_group'])
                composer = factory.get('/lfg/create/', {'community_id': 20})
                composer.web_user = actor
                self.assertEqual(unwrap(views_pages.lfg_create)(composer).status_code, 403)
                post = factory.post('/api/lfg/', {'community_id': 20, 'game_name': 'FFXIV', 'title': 'Test'},
                                    content_type='application/json')
                post.web_user = actor
                outcome = unwrap(views_discovery.api_lfg_list)(post)
                self.assertEqual(outcome.status_code, 403)
                self.assertEqual(json.loads(outcome.content)['code'], 'community_membership_required')

    def test_verified_member_cannot_manage_roster_or_roles(self):
        request = RequestFactory().post(reverse('group_access', args=[20]), {
            'action': 'set_member', 'username': 'guest', 'role': 'officer',
        })
        request.web_user = SimpleNamespace(id=2)
        with patch.object(views, 'get_db_session', self.db), patch.object(views.messages, 'error') as error:
            self.assertEqual(views.manage(request, 20).status_code, 302)
            error.assert_called_once()
        with self.db() as db:
            self.assertFalse(db.query(WebCommunityMember).filter_by(user_id=3).first())

    def test_alert_opt_in_and_rsvp_reminders_are_independent(self):
        with self.db() as db:
            _, group, rows = self.group(db)
            access.user_policy(db, 20, 2, create=True).event_alerts = True
            access.user_policy(db, 10, 5, create=True).event_alerts = True
            event = WebCommunityEvent(community_id=20, created_by=1, title='Run', starts_at=self.now + 1800,
                                     created_at=self.now, updated_at=self.now)
            db.add(event)
            db.flush()
            db.add(WebCommunityEventRSVP(event_id=event.id, user_id=3, status='going', created_at=self.now))
            group_alerts.schedule_notice(db, group, rows, event, 1, self.now)
            self.assertEqual(group_alerts.queue_due_reminders(db, self.now), 1)
            self.assertEqual(group_alerts.queue_due_reminders(db, self.now), 0)
            self.assertEqual({(n.user_id, n.notification_type) for n in db.query(WebNotification)},
                             {(2, 'group_event_new'), (3, 'group_event_remind')})
