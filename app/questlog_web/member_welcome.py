"""QuestLog member join activity helpers.

Member join activity uses the normal post, like, and comment tables. This keeps
welcomes inside the existing moderation and interaction system without adding a
second reaction model.
"""

import secrets
import time

from .helpers import generate_post_public_id
from .models import WebPost


WELCOME_OPENERS = (
    "Pull up a chair.",
    "Grab a controller.",
    "Welcome to the party.",
    "The fire is warm and the lobby is open.",
    "A new adventure starts here.",
    "Another player has entered the lobby.",
    "The party just got stronger.",
    "There is always room for one more.",
    "A fresh quest has begun.",
    "The community gained a new teammate.",
)

WELCOME_FINISHERS = (
    "We are glad you are here.",
    "Tell us what you have been playing.",
    "May your queues be short and your loot be legendary.",
    "Say hello and help them feel at home.",
    "Share a favorite game when you are ready.",
    "Here is to good games and even better company.",
    "Help us give them a proper QuestLog welcome.",
    "May the next checkpoint be close.",
    "Let the good runs begin.",
    "Welcome them to Casual Heroes.",
)

# Ten openers times ten finishers gives exactly 100 possible welcome messages.
WELCOME_MESSAGES = tuple(
    f"{opener} {finisher}"
    for opener in WELCOME_OPENERS
    for finisher in WELCOME_FINISHERS
)


def ensure_member_joined_post(db, user, created_at=None):
    """Create one interactive member-join activity post for a verified user."""
    if not user or not user.id or not user.email_verified:
        return None

    existing = db.query(WebPost).filter(
        WebPost.author_id == user.id,
        WebPost.post_type == 'member_joined',
    ).first()
    if existing:
        return existing

    now = int(created_at or time.time())
    post = WebPost(
        author_id=user.id,
        public_id=generate_post_public_id(),
        content=secrets.choice(WELCOME_MESSAGES),
        post_type='member_joined',
        created_at=now,
        updated_at=now,
    )
    db.add(post)
    db.flush()
    return post
