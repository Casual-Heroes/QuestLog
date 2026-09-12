"""Transparent XP and Legacy rewards.

Flair ownership/equipping is intentionally not handled here. The existing
flair system remains independent and unchanged.
"""


XP_LEVEL_MILESTONE_HP = {
    5: 25,
    10: 50,
    25: 150,
    50: 400,
    75: 750,
    99: 1500,
}


LEGACY_MILESTONE_HP = {
    100: 100,
    500: 500,
    2000: 1500,
    7500: 5000,
    25000: 15000,
}


LEGACY_REWARD_TIERS = (
    {
        'threshold': 0,
        'name': 'Wanderer',
        'community_slots': 0,
        'post_characters': 1000,
        'rewards': ('Build your QuestLog and keep your activity history',),
    },
    {
        'threshold': 100,
        'name': 'Community Builder',
        'community_slots': 1,
        'post_characters': 1000,
        'rewards': (
            'Create and run your first public community',
            'Schedule game nights, organize LFGs, and connect your community home',
        ),
    },
    {
        'threshold': 500,
        'name': 'Ranger',
        'community_slots': 1,
        'post_characters': 1500,
        'rewards': (
            'Take your place in the public Legacy Hall',
            'Your profile carries the Ranger Legacy mark',
            'Write posts up to 1,500 characters',
        ),
    },
    {
        'threshold': 2000,
        'name': 'Warden',
        'community_slots': 1,
        'post_characters': 2500,
        'rewards': (
            'Your Warden story is placed ahead of Ranger entries in the Legacy Hall',
            'Your profile carries the Warden Legacy mark',
            'Write posts up to 2,500 characters',
        ),
    },
    {
        'threshold': 7500,
        'name': 'Champion',
        'community_slots': 1,
        'post_characters': 4000,
        'rewards': (
            'Receive featured Champion placement in the Legacy Hall',
            'Your profile carries the Champion Legacy mark',
            'Write posts up to 4,000 characters',
        ),
    },
    {
        'threshold': 25000,
        'name': 'Ascendant',
        'community_slots': 1,
        'post_characters': 6000,
        'rewards': (
            'Hold an Ascendant place at the top of the Legacy Hall',
            'Your profile carries the Ascendant Legacy mark',
            'Write posts up to 6,000 characters',
        ),
    },
)


def legacy_reward_tier(score):
    score = max(0, int(score or 0))
    current = LEGACY_REWARD_TIERS[0]
    for reward in LEGACY_REWARD_TIERS:
        if score >= reward['threshold']:
            current = reward
        else:
            break
    return current


def legacy_reward_states(score):
    score = max(0, int(score or 0))
    return [
        {
            **reward,
            'hero_points': LEGACY_MILESTONE_HP.get(reward['threshold'], 0),
            'unlocked': score >= reward['threshold'],
            'needed': max(0, reward['threshold'] - score),
        }
        for reward in LEGACY_REWARD_TIERS
    ]


def community_slot_limit(web_user):
    if web_user and (
        getattr(web_user, 'is_admin', False) or getattr(web_user, 'is_mod', False)
    ):
        return 25
    return legacy_reward_tier(getattr(web_user, 'legacy_score', 0))['community_slots']


def next_community_slot_reward(score, current_limit=None):
    score = max(0, int(score or 0))
    current_limit = (
        legacy_reward_tier(score)['community_slots']
        if current_limit is None else int(current_limit)
    )
    for reward in LEGACY_REWARD_TIERS:
        if reward['community_slots'] > current_limit:
            return {
                'threshold': reward['threshold'],
                'slots': reward['community_slots'],
                'needed': max(0, reward['threshold'] - score),
                'name': reward['name'],
            }
    return None


def post_character_limit(web_user):
    if web_user and getattr(web_user, 'is_admin', False):
        return 6000
    legacy_limit = legacy_reward_tier(
        getattr(web_user, 'legacy_score', 0)
    )['post_characters']
    # Champion subscriptions retain their existing publishing convenience, but
    # no longer multiply earned XP.
    if web_user and getattr(web_user, 'is_hero', False):
        return max(4000, legacy_limit)
    return legacy_limit


def post_image_limit(web_user):
    """Return the number of images the member may attach to one post."""
    if web_user and (
        getattr(web_user, 'is_admin', False)
        or getattr(web_user, 'is_hero', False)
    ):
        return 8
    return 4


def crossed_xp_milestone_rewards(old_level, new_level):
    return [
        (level, bonus)
        for level, bonus in XP_LEVEL_MILESTONE_HP.items()
        if int(old_level or 1) < level <= int(new_level or 1)
    ]


def earned_legacy_milestone_rewards(score):
    score = max(0, int(score or 0))
    return [
        (threshold, bonus)
        for threshold, bonus in LEGACY_MILESTONE_HP.items()
        if threshold <= score
    ]


def crossed_legacy_milestone_rewards(old_score, new_score):
    old_score = max(0, int(old_score or 0))
    new_score = max(0, int(new_score or 0))
    return [
        (threshold, bonus)
        for threshold, bonus in LEGACY_MILESTONE_HP.items()
        if old_score < threshold <= new_score
    ]
