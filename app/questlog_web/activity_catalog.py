"""Canonical, player-readable activity taxonomy for QuestLog ledgers.

The existing XP and Legacy ledgers retain their historical ``action_type``
values. This module translates those implementation names into stable domain
events and plain-language reasons without exposing internal reference IDs.
"""

from datetime import datetime, timezone


SOURCE_LABELS = {
    'web': 'QuestLog',
    'steam': 'Steam',
    'discord': 'Discord',
    'fluxer': 'Fluxer',
    'ffxiv': 'Final Fantasy XIV',
    '7dtd': '7 Days to Die',
    'dayz': 'DayZ',
    'minecraft': 'Minecraft',
    'palworld': 'Palworld',
    'soulmask': 'Soulmask',
    'hytale': 'Hytale',
    'admin': 'QuestLog moderation',
    'system': 'QuestLog',
}


# (ledger, historical action_type) -> canonical event metadata.
# Unknown historical actions still receive a safe readable fallback.
ACTIVITY_DEFINITIONS = {
    ('xp', 'daily_visit'): ('session.returned', 'Came back to QuestLog', 'Your first QuestLog visit today.', 'compass'),
    ('xp', 'like'): ('social.like_given', 'Supported a post', 'You liked something another player shared.', 'heart'),
    ('xp', 'follow'): ('social.player_followed', 'Followed a player', 'You chose to keep up with another player.', 'user-plus'),
    ('xp', 'share'): ('social.post_shared', 'Shared a post', 'You helped another player’s post reach more people.', 'share'),
    ('xp', 'post'): ('social.post_created', 'Shared something with players', 'You published a post on QuestLog.', 'pen'),
    ('xp', 'post_create'): ('guide.published', 'Published an FFXIV guide', 'You shared an FFXIV job guide.', 'book-open'),
    ('xp', 'comment_create'): ('guide.comment_created', 'Helped with an FFXIV guide', 'You joined an FFXIV guide discussion.', 'comment'),
    ('xp', 'article_published'): ('article.published', 'Published an article', 'You published a QuestLog article.', 'newspaper'),
    ('xp', 'article_comment'): ('article.comment_created', 'Joined an article discussion', 'You left a comment on an article.', 'comment'),
    ('xp', 'guide_published'): ('guide.published', 'Published a Soulslike guide', 'You shared a guide with other players.', 'book-open'),
    ('xp', 'guide_comment'): ('guide.comment_created', 'Helped with a guide', 'You joined a guide discussion.', 'comment'),
    ('xp', 'steam_achievement'): ('game.achievement_unlocked', 'Unlocked a Steam achievement', 'Steam verified a new achievement.', 'trophy'),
    ('xp', 'steam_hours'): ('game.playtime_milestone', 'Reached a Steam playtime milestone', 'Steam verified more time in a game you play.', 'clock'),
    ('xp', 'steam_game_launch'): ('game.session_started', 'Started playing on Steam', 'QuestLog saw you start a Steam game.', 'gamepad'),
    ('xp', 'invite'): ('identity.referral_activated', 'Brought in an active player', 'A player you invited joined and became active.', 'user-friends'),
    ('xp', 'sl_build_create'): ('build.created', 'Created a Remnant 2 build', 'You saved a new Remnant 2 build.', 'tools'),
    ('xp', 'sl_run_complete'): ('run.completed', 'Completed a Remnant 2 run', 'You finished and recorded a Remnant 2 run.', 'flag-checkered'),
    ('xp', 'ffxiv_char_linked'): ('identity.game_connected', 'Connected an FFXIV character', 'You connected a Lodestone character to your QuestLog.', 'link'),
    ('xp', 'discord_progress_migration'): ('identity.discord_progress_imported', 'Discord progress carried into QuestLog', 'Your existing Discord XP was moved into your unified QuestLog history.', 'link'),
    ('xp', 'discord_token_migration'): ('identity.discord_rewards_imported', 'Discord rewards carried into QuestLog', 'Your existing Discord Hero Tokens were preserved as Hero Points.', 'link'),
    ('xp', 'discord_message'): ('community.discord_message', 'Joined the conversation', 'You were active in a connected Discord community.', 'comment'),
    ('xp', 'discord_media'): ('community.discord_media', 'Shared something with your community', 'You shared media in a connected Discord community.', 'image'),
    ('xp', 'discord_reaction'): ('community.discord_reaction', 'Reacted with your community', 'You joined in through a reaction in a connected Discord community.', 'smile'),
    ('xp', 'discord_voice'): ('community.discord_voice', 'Spent time together in voice', 'You joined other players in a connected Discord voice channel.', 'headset'),
    ('xp', 'discord_gaming'): ('game.discord_session', 'Played through your community', 'Discord recorded gaming activity in a connected QuestLog community.', 'gamepad'),
    ('xp', 'fluxer_message'): ('community.fluxer_message', 'Joined a Fluxer conversation', 'Historical Fluxer community activity was recorded.', 'comment'),
    ('xp', 'fluxer_reaction'): ('community.fluxer_reaction', 'Reacted in Fluxer', 'Historical Fluxer reaction activity was recorded.', 'smile'),
    ('xp', 'fluxer_voice'): ('community.fluxer_voice', 'Spent time in Fluxer voice', 'Historical Fluxer voice activity was recorded.', 'headset'),
    ('xp', 'xp_reversal'): ('progress.xp_reversed', 'XP adjustment', 'An invalid or duplicate XP award was reversed.', 'undo'),
    ('legacy', 'post_liked'): ('impact.post_liked', 'Your post helped someone', 'Another player liked something you shared.', 'heart'),
    ('legacy', 'post_shared'): ('impact.post_shared', 'Your post was shared', 'Another player thought your post was worth passing along.', 'share'),
    ('legacy', 'gained_follower'): ('impact.player_followed', 'A player followed you', 'Someone chose to keep up with what you do.', 'user-plus'),
    ('legacy', 'comment_received'): ('impact.discussion_started', 'Your post started a discussion', 'Another player joined the conversation on your post.', 'comments'),
    ('legacy', 'community_member_joined'): ('community.member_joined', 'Your community grew', 'A player joined a community you run.', 'users'),
    ('legacy', 'lfg_group_filled'): ('lfg.filled', 'Filled an LFG group', 'A group you organized found the players it needed.', 'users'),
    ('legacy', 'lfg_completed'): ('lfg.completed', 'Completed an LFG session', 'A group you organized played and completed its session.', 'check-circle'),
    ('legacy', 'event_hosted'): ('community.event_hosted', 'Hosted a community event', 'You brought players together for a community event.', 'calendar-check'),
    ('legacy', 'comment_helpful'): ('impact.comment_helpful', 'Helped another player', 'Players marked one of your comments as helpful.', 'hands-helping'),
    ('legacy', 'referral_active'): ('identity.referral_activated', 'Brought in an active player', 'A player you invited joined and became active.', 'user-friends'),
    ('legacy', 'most_helpful_vote'): ('recognition.most_helpful', 'Recognized by the community', 'Players selected you for a monthly community award.', 'award'),
    ('legacy', 'report_upheld'): ('trust.report_upheld', 'Legacy adjustment', 'A confirmed moderation report reduced your Legacy.', 'shield-alt'),
    ('legacy', 'temp_ban'): ('trust.temporary_ban', 'Legacy adjustment', 'A temporary moderation action reduced your Legacy.', 'shield-alt'),
    ('legacy', 'legacy_reversal'): ('progress.legacy_reversed', 'Legacy adjustment', 'An invalid or duplicate Legacy award was reversed.', 'undo'),
}


def _domain_for(action_type):
    if action_type.startswith('ffxiv_'):
        return 'game'
    if action_type.startswith(('ingame_', '7dtd_', 'steam_')):
        return 'game'
    if 'lfg' in action_type:
        return 'lfg'
    if action_type.startswith(('community_', 'event_')):
        return 'community'
    if action_type.startswith(('post_', 'comment_', 'gained_')):
        return 'social'
    return 'progress'


def activity_definition(ledger, action_type):
    """Return canonical metadata for a stored XP or Legacy action."""
    definition = ACTIVITY_DEFINITIONS.get((ledger, action_type))
    if definition:
        canonical, label, reason, icon = definition
    else:
        label = action_type.replace('_', ' ').strip().title() or 'QuestLog activity'
        canonical = f'{_domain_for(action_type)}.{action_type}'
        reason = f'QuestLog recorded: {label.lower()}.'
        icon = 'circle'
    return {
        'canonical_event': canonical,
        'label': label,
        'reason': reason,
        'icon': icon,
    }


def present_activity_event(ledger, action_type, amount, source, created_at):
    """Return one privacy-safe ledger row for member-facing history."""
    definition = activity_definition(ledger, action_type)
    timestamp = int(created_at or 0)
    occurred_at = datetime.fromtimestamp(timestamp, tz=timezone.utc)
    return {
        'ledger': ledger,
        'action_type': action_type,
        'canonical_event': definition['canonical_event'],
        'label': definition['label'],
        'reason': definition['reason'],
        'icon': definition['icon'],
        'amount': int(amount or 0),
        'source': SOURCE_LABELS.get(source, (source or 'QuestLog').replace('_', ' ').title()),
        'created_at': timestamp,
        'created_label': occurred_at.strftime('%b %-d, %Y · %-I:%M %p UTC'),
    }
