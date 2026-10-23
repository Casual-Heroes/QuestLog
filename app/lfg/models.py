"""Compatibility-safe ownership facade for LFG persistence models.

The SQLAlchemy table definitions remain registered through the legacy model
registry so existing relationships and table identities are unchanged.
"""

from app.questlog_web.models import (
    WebLFGGameConfig,
    WebLFGGroup,
    WebLFGMember,
    WebPlayTogetherRequest,
    WebUser,
    WebCommunity,
    WebCommunityBotConfig,
    WebCommunityMember,
    WebCommunityPost,
    WebDMConversation,
    WebDMMessage,
    WebDMReadState,
    WebFollow,
    WebPost,
)

__all__ = [
    'WebLFGGameConfig',
    'WebLFGGroup',
    'WebLFGMember',
    'WebPlayTogetherRequest',
    'WebUser',
    'WebCommunity',
    'WebCommunityBotConfig',
    'WebCommunityMember',
    'WebCommunityPost',
    'WebDMConversation',
    'WebDMMessage',
    'WebDMReadState',
    'WebFollow',
    'WebPost',
]
