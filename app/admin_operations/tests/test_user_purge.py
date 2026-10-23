from django.test import SimpleTestCase
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.admin_operations.views_admin import (
    _delete_user_lfg_data,
    _remove_banned_user_public_content,
)
from app.questlog_web.models import (
    WebArticle,
    WebArticleComment,
    WebComment,
    WebCommunity,
    WebCommunityEvent,
    WebCommunityEventRSVP,
    WebCommunityPost,
    WebCreatorProfile,
    WebEsoBuild,
    WebFfxivGuide,
    WebFfxivGuideComment,
    WebLFGGroup,
    WebLFGMember,
    WebPost,
    WebUser,
)


class UserPurgeLfgTests(SimpleTestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        WebUser.__table__.create(self.engine)
        WebLFGGroup.__table__.create(self.engine)
        WebLFGMember.__table__.create(self.engine)
        self.Session = sessionmaker(bind=self.engine)

    def tearDown(self):
        self.engine.dispose()

    def test_owned_groups_and_all_related_memberships_are_removed(self):
        db = self.Session()
        purged = WebUser(
            id=1, username="purged", created_at=1, updated_at=1,
        )
        other = WebUser(
            id=2, username="other", created_at=1, updated_at=1,
        )
        owned_group = WebLFGGroup(
            id=10,
            creator_id=purged.id,
            title="Owned",
            game_name="Game",
            created_at=1,
            updated_at=1,
        )
        other_group = WebLFGGroup(
            id=20,
            creator_id=other.id,
            title="Other",
            game_name="Game",
            created_at=1,
            updated_at=1,
        )
        db.add_all([purged, other, owned_group, other_group])
        db.flush()
        db.add_all([
            WebLFGMember(
                group_id=owned_group.id,
                user_id=purged.id,
                is_creator=True,
                joined_at=1,
            ),
            WebLFGMember(
                group_id=owned_group.id,
                user_id=other.id,
                joined_at=1,
            ),
            WebLFGMember(
                group_id=other_group.id,
                user_id=purged.id,
                joined_at=1,
            ),
            WebLFGMember(
                group_id=other_group.id,
                user_id=other.id,
                joined_at=1,
            ),
        ])
        db.commit()
        owned_group_id = owned_group.id
        other_group_id = other_group.id
        other_user_id = other.id

        _delete_user_lfg_data(db, purged.id)
        db.commit()

        self.assertIsNone(db.get(WebLFGGroup, owned_group_id))
        self.assertIsNotNone(db.get(WebLFGGroup, other_group_id))
        remaining = db.query(WebLFGMember).all()
        self.assertEqual(len(remaining), 1)
        self.assertEqual(remaining[0].group_id, other_group_id)
        self.assertEqual(remaining[0].user_id, other_user_id)
        db.close()


class UserBanContentTests(SimpleTestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        for model in (
            WebUser, WebCommunity, WebLFGGroup, WebLFGMember, WebPost,
            WebComment, WebCommunityPost, WebCommunityEvent,
            WebCommunityEventRSVP, WebCreatorProfile, WebArticle,
            WebArticleComment, WebEsoBuild, WebFfxivGuide,
            WebFfxivGuideComment,
        ):
            model.__table__.create(self.engine)
        self.Session = sessionmaker(bind=self.engine)

    def tearDown(self):
        self.engine.dispose()

    def test_ban_withdraws_public_content_and_lfg_activity(self):
        db = self.Session()
        banned = WebUser(
            id=1, username="banned", created_at=1, updated_at=1,
            allow_discovery=True, is_hidden=False, is_live=1,
            current_game="PUBG",
        )
        other = WebUser(id=2, username="other", created_at=1, updated_at=1)
        community = WebCommunity(
            id=1, name="Community", owner_id=other.id, created_at=1, updated_at=1,
        )
        owned_group = WebLFGGroup(
            id=10, creator_id=banned.id, title="Owned", game_name="PUBG",
            status="open", current_size=2, allow_network_discovery=True,
            created_at=1, updated_at=1,
        )
        other_group = WebLFGGroup(
            id=20, creator_id=other.id, title="Other", game_name="Game",
            status="open", current_size=2, created_at=1, updated_at=1,
        )
        db.add_all([banned, other, community, owned_group, other_group])
        db.flush()
        db.add_all([
            WebLFGMember(group_id=10, user_id=1, is_creator=True, status="joined", joined_at=1),
            WebLFGMember(group_id=10, user_id=2, status="joined", joined_at=1),
            WebLFGMember(group_id=20, user_id=1, status="joined", joined_at=1),
            WebLFGMember(group_id=20, user_id=2, status="joined", joined_at=1),
            WebPost(id=1, author_id=1, content="probe", post_type="text", created_at=1, updated_at=1),
            WebPost(id=2, author_id=2, lfg_group_id=10, post_type="text", created_at=1, updated_at=1),
            WebCommunityPost(id=1, community_id=1, author_id=1, content="probe", created_at=1, updated_at=1),
            WebCommunityPost(id=2, community_id=1, author_id=2, lfg_group_id=10, created_at=1, updated_at=1),
            WebComment(id=1, post_id=1, author_id=1, content="probe", created_at=1, updated_at=1),
        ])
        db.commit()

        counts = _remove_banned_user_public_content(db, banned, 100)
        db.commit()

        db.refresh(banned)
        self.assertTrue(banned.is_hidden)
        self.assertFalse(banned.allow_discovery)
        self.assertEqual(banned.is_live, 0)
        self.assertIsNone(banned.current_game)
        self.assertTrue(db.get(WebPost, 1).is_deleted)
        self.assertTrue(db.get(WebPost, 2).is_deleted)
        self.assertTrue(db.get(WebCommunityPost, 1).is_deleted)
        self.assertTrue(db.get(WebCommunityPost, 2).is_deleted)
        self.assertTrue(db.get(WebComment, 1).is_deleted)
        self.assertEqual(db.get(WebLFGGroup, 10).status, "cancelled")
        self.assertFalse(db.get(WebLFGGroup, 10).allow_network_discovery)
        self.assertEqual(db.get(WebLFGGroup, 20).current_size, 1)
        self.assertEqual(
            db.query(WebLFGMember).filter_by(group_id=20, user_id=1).one().status,
            "left",
        )
        self.assertEqual(counts['lfg_groups'], 1)

        rerun = _remove_banned_user_public_content(db, banned, 101)
        self.assertEqual(rerun['posts'], 0)
        self.assertEqual(rerun['lfg_groups'], 0)
        db.close()
