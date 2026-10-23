"""Shared social model imports exposed from the application boundary.

The account, community, and social tables are foundational QuestLog records
used by several applications. Their existing SQLAlchemy definitions remain in
the shared model registry so table metadata is registered exactly once.
"""

from app.questlog_web.models import (  # noqa: F401
    WebComment,
    WebCommentLike,
    WebCommunity,
    WebCommunityEvent,
    WebCommunityMember,
    WebCommunityPost,
    WebCommunityPostImage,
    WebDMConversation,
    WebDMMessage,
    WebDMReadState,
    WebFollow,
    WebLike,
    WebNotification,
    WebPost,
    WebPostEdit,
    WebPostImage,
    WebUser,
    WebUserBlock,
)
