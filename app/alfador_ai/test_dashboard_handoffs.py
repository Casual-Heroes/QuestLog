from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlencode
from uuid import UUID

from django.conf import settings
from django.http import Http404
from sqlalchemy import select

from questlog_dispatcher import state, workflow
from questlog_dispatcher.tests import DispatcherTests
from questlog_handoff_reviews import context, store
from questlog_handoff_reviews.test_context import descriptor, envelope
from questlog_handoff_reviews.tests import ReviewTests
from . import web_body

from django.test import RequestFactory, SimpleTestCase

from . import dashboard_handoffs as handoffs


class DashboardHandoffsTests(SimpleTestCase):
    def test_web_owner_without_django_superuser_cannot_read_mailbox(self):
        request = RequestFactory().get('/elric/')
        request.web_user = SimpleNamespace(id=7, is_admin=True)
        request.user = SimpleNamespace(is_authenticated=True, is_superuser=False)
        with patch.object(handoffs, 'session') as session:
            self.assertIsNone(handoffs.mailbox(request))
        session.assert_not_called()

    def test_mailbox_checks_the_existing_owner_allowlist(self):
        request = RequestFactory().get('/elric/')
        request.web_user = SimpleNamespace(id=7, is_admin=True)
        request.user = SimpleNamespace(is_authenticated=True, is_superuser=True)
        with patch.object(handoffs, 'session') as session, patch.object(
            handoffs.store, 'authorized', side_effect=handoffs.store.Rejected('not_permitted', 403),
        ) as allowed:
            self.assertIsNone(handoffs.mailbox(request))
            db = session.return_value.__enter__.return_value
            allowed.assert_called_once_with(db, 7)
            db.execute.assert_not_called()

    def test_only_a_matching_verified_receipt_is_marked_complete(self):
        row = {'id': '12c375e2-877d-446d-aa46-c5d15badc623', 'path': 'reports/a.md', 'source': 'server_b',
               'status': 'approved', 'plan': {'target': 'desktop'},
               'execution': {'state': 'completed'}}
        self.assertEqual(handoffs.card(row)['status'], 'Approved')
        row['execution']['verified_receipt'] = {'receipt_name': 'fixture.json'}
        card = handoffs.card(row)
        self.assertEqual(card['status'], 'Verified completion')
        self.assertEqual(card['target'], 'Mythic · Desktop')
        self.assertEqual(card['url'], '/elric/handoffs/12c375e2-877d-446d-aa46-c5d15badc623/')

class DashboardDecisionTests(SimpleTestCase):
    setUpBase = ReviewTests.setUp
    db = ReviewTests.db
    assignment = DispatcherTests.assignment

    def setUp(self):
        DispatcherTests.setUp(self)
        self.enterContext(patch.dict('os.environ', {'ALFADOR_WEB_OWNER_ID': '1'}))
        self.enterContext(patch.object(web_body, 'get_web_user', return_value=self.user))
        self.enterContext(patch.object(handoffs, 'session', self.db))

    def packet(self):
        arrived = ReviewTests.arrived(self)
        assignment = self.assignment('review')
        detail = descriptor(arrived['sha256'])
        detail.update(requested_action='review_only', proposed_command=assignment['instructions'])
        with self.db() as db:
            context.configure(db, True)
            context.save(db, arrived['id'], arrived['sha256'],
                         context.interpret(arrived['sha256'], envelope(detail)))
            row = db.execute(select(store.reviews).where(store.reviews.c.id == arrived['id'])).mappings().one()
            prepared = store.decision(db, 1, row['id'], {
                'action': 'prepare', 'expected_revision': row['revision'], 'sha256': row['sha256'],
                'plan': {'summary': detail['summary'], 'action': 'review_only',
                         'target': 'server_b', 'command': detail['proposed_command']},
            })
            task = workflow.bind_review(db, prepared['id'], prepared['revision'], prepared['plan_digest'],
                                        assignment, 1)
            return handoffs.selected_review(db, row['id']), task

    def request(self, row, payload=None, with_csrf=True):
        identity = UUID(row['id'])
        url = f'/elric/handoffs/{identity}/'
        token = 'a' * 32
        if payload is None:
            request = RequestFactory().get(url)
        else:
            fields = {**payload, 'csrfmiddlewaretoken': token}
            request = RequestFactory().post(url, urlencode(fields),
                                           content_type='application/x-www-form-urlencoded')
            if with_csrf:
                request.COOKIES[settings.CSRF_COOKIE_NAME] = token
        request.session = {'web_user_id': 1}
        request.user = self.site
        request.web_user = self.user
        return request

    def form(self, row, decision='approve'):
        return {'decision': decision, 'revision': str(row['revision']), 'sha256': row['sha256'],
                'plan_digest': row['plan_digest'] or '', 'continuation_digest': '',
                'context_digest': (row.get('context') or {}).get('context_digest', '')}

    def test_actionable_discord_notice_opens_the_bound_review_once(self):
        from django.urls import resolve
        from urllib.parse import urlsplit
        from app.fluxer_guild.models import WebFluxerWebhookConfig
        from questlog_handoff_reviews import worker

        row, _ = self.packet()
        ReviewTests.configure(self)
        with self.db() as db:
            db.query(WebFluxerWebhookConfig).update(dict(channel_id=None, discord_webhook_url="fixture"))
        with (patch.object(worker, "session", self.db),
              patch.object(worker.time, "time", return_value=1001),
              patch("app.questlog_web.lfg_delivery.read_webhook_secret", return_value="fixture"),
              patch.object(worker, "send_discord", return_value=True) as send):
            self.assertEqual(worker.notices()["notices"], 1)
            self.assertEqual(worker.notices()["notices"], 0)
        send.assert_called_once()
        payload = send.call_args.args[1]
        self.assertNotIn("candidate.zip", str(payload))
        self.assertNotIn(row["sha256"], str(payload))
        self.assertNotIn(row["plan"]["command"], str(payload))
        target = urlsplit(payload["url"])
        match = resolve(target.path)
        self.assertEqual(match.kwargs["identity"], UUID(row["id"]))
        self.assertContains(match.func(self.request(row), **match.kwargs), "Approve request")
        denied = self.request(row)
        denied.user = SimpleNamespace(is_authenticated=True, is_superuser=False)
        with self.assertRaises(Http404):
            match.func(denied, **match.kwargs)

    def test_review_and_approval_use_the_exact_bound_task(self):
        row, task = self.packet()
        identity = UUID(row['id'])
        request = self.request(row)
        with self.db() as db:
            self.assertEqual([item['id'] for item in handoffs.execution.pending_owner_reviews(db)], [row['id']])
        self.assertEqual(len(handoffs.mailbox(request)['inbox']), 1)
        page = handoffs.review(request, identity)
        self.assertContains(page, 'Approve request')
        self.assertContains(page, 'Perform the exact synthetic scoped task.')
        self.assertIn('no-store', page['Cache-Control'])
        self.assertEqual(handoffs.review(self.request(row, self.form(row), with_csrf=False), identity).status_code, 403)
        stale = self.form(row)
        stale['sha256'] = 'b' * 64
        self.assertEqual(handoffs.review(self.request(row, stale), identity).status_code, 409)
        response = handoffs.review(self.request(row, self.form(row)), identity)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response['Location'], '/elric/?mail=outbox#handoff-messages')
        with self.db() as db:
            self.assertEqual(state.latest(db, 'dispatcher_task', task['id'])['state'], 'queued')
        self.assertEqual(handoffs.review(self.request(row, self.form(row)), identity).status_code, 409)
        self.assertFalse(handoffs.mailbox(request)['inbox'])

    def test_information_has_details_but_no_approval_controls(self):
        row = ReviewTests.arrived(self)
        identity = UUID(row['id'])
        request = self.request(row)
        self.assertFalse(handoffs.mailbox(request)['inbox'])
        self.assertIn('Device update', handoffs.mailbox(request)['updates'][0]['status'])
        page = handoffs.review(request, identity)
        self.assertNotContains(page, 'Approve request')
        with self.db() as db:
            selected = handoffs.selected_review(db, row['id'])
        self.assertEqual(handoffs.review(self.request(row, self.form(selected)), identity).status_code, 409)
        request.user = SimpleNamespace(is_authenticated=True, is_superuser=False)
        with self.assertRaises(Http404):
            handoffs.review(request, identity)
