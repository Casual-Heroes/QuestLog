"""SQLAlchemy models owned by the Fluxer Guild application."""

import time

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    Float,
    ForeignKey,
    Index,
    Integer,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import relationship

from app.models import Base

class WebFluxerWebhookConfig(Base):
    """
    Stores Fluxer webhook URLs for each event type.
    The web platform posts embeds to these URLs when events occur.
    One row per event_type; update in place via admin panel.
    """
    __tablename__ = 'web_fluxer_webhook_configs'

    id = Column(Integer, primary_key=True, autoincrement=True)
    event_type = Column(String(50), nullable=False, unique=True)  # new_post, new_member, giveaway_start, giveaway_winner
    label = Column(String(100), nullable=False)  # human-friendly name shown in admin
    webhook_url = Column(String(1000), nullable=True)  # legacy - no longer used
    discord_webhook_url = Column(String(1000), nullable=True)  # Discord webhook URL for new_post broadcasts
    is_enabled = Column(Boolean, default=False)
    guild_id = Column(String(32), nullable=True)
    channel_id = Column(String(32), nullable=True)
    channel_name = Column(String(200), nullable=True)
    embed_color = Column(String(7), nullable=True)      # hex like #5865F2
    message_template = Column(Text, nullable=True)      # welcome message body (new_member only)
    embed_title = Column(String(255), nullable=True)    # custom embed title override
    embed_footer = Column(String(255), nullable=True)   # custom embed footer override
    mention_role_id = Column(String(32), nullable=True) # Fluxer role ID to @mention on post
    created_at = Column(BigInteger, nullable=False)
    updated_at = Column(BigInteger, nullable=False)

    def __repr__(self):
        return f"<WebFluxerWebhookConfig {self.event_type} enabled={self.is_enabled}>"



class WebFluxerGuildChannel(Base):
    """
    Cached list of text channels per Fluxer guild.
    Bot syncs this on startup and guild join.
    Used by the admin panel channel picker.
    """
    __tablename__ = 'web_fluxer_guild_channels'

    id = Column(Integer, primary_key=True, autoincrement=True)
    guild_id = Column(String(32), nullable=False)
    guild_name = Column(String(200), nullable=True)
    channel_id = Column(String(32), nullable=False)
    channel_name = Column(String(200), nullable=False)
    channel_type = Column(Integer, default=0)   # 0=text, 5=news
    synced_at = Column(BigInteger, nullable=False)

    __table_args__ = (
        UniqueConstraint('guild_id', 'channel_id', name='uq_fluxer_guild_channel'),
    )

    def __repr__(self):
        return f"<WebFluxerGuildChannel {self.guild_id}#{self.channel_name}>"



class WebFluxerGuildRole(Base):
    """
    Cached list of roles per Fluxer guild.
    Bot syncs this on startup via /ql/api/internal/guild-roles/.
    Used by the admin panel role picker (auto-role, LFG notify role, etc.).
    """
    __tablename__ = 'web_fluxer_guild_roles'

    id = Column(Integer, primary_key=True, autoincrement=True)
    guild_id = Column(String(32), nullable=False)
    role_id = Column(String(32), nullable=False)
    role_name = Column(String(200), nullable=False)
    role_color = Column(Integer, default=0)     # decimal color (0 = no color)
    position = Column(Integer, default=0)       # higher = higher in hierarchy
    is_managed = Column(Integer, default=0)     # 1 = bot-managed (can't assign)
    synced_at = Column(BigInteger, nullable=False)

    __table_args__ = (
        UniqueConstraint('guild_id', 'role_id', name='uq_fluxer_guild_role'),
    )

    def __repr__(self):
        return f"<WebFluxerGuildRole {self.guild_id}#{self.role_name}>"



class WebFluxerRoleUpdate(Base):
    """
    Queue for flair changes that need to be synced to Fluxer roles.
    Written by the site when a user equips/unequips a flair.
    Polled by the Fluxer bot every 10s to apply role changes.
    """
    __tablename__ = 'fluxer_pending_role_updates'

    id = Column(Integer, primary_key=True, autoincrement=True)
    web_user_id = Column(Integer, nullable=False, index=True)
    action = Column(String(20), nullable=False)      # 'set_flair' or 'clear_flair'
    flair_emoji = Column(String(20), nullable=True)
    flair_name = Column(String(100), nullable=True)
    created_at = Column(BigInteger, nullable=False)
    processed_at = Column(BigInteger, nullable=True)

    __table_args__ = (
        Index('idx_role_update_pending', 'processed_at', 'created_at'),
    )

    def __repr__(self):
        return f"<WebFluxerRoleUpdate user={self.web_user_id} action={self.action}>"



class WebFluxerGuildAction(Base):
    """
    Queue for actions the dashboard requests the bot to perform in a Fluxer guild.
    Written by the site API. Polled by the bot every 15s.

    action_type: 'create_role'
    payload_json: JSON dict with action params (name, permissions, color, hoist, mentionable)
    status: 'pending' | 'done' | 'failed'
    result_json: JSON dict set by bot after execution ({role_id, role_name} on success, {error} on failure)
    """
    __tablename__ = 'web_fluxer_guild_actions'

    id = Column(Integer, primary_key=True, autoincrement=True)
    guild_id = Column(String(25), nullable=False, index=True)
    action_type = Column(String(30), nullable=False)
    payload_json = Column(Text, nullable=False)
    status = Column(String(20), nullable=False, default='pending')
    created_at = Column(BigInteger, nullable=False)
    processed_at = Column(BigInteger, nullable=True)
    result_json = Column(Text, nullable=True)

    __table_args__ = (
        Index('idx_guild_action_pending', 'guild_id', 'status', 'created_at'),
    )

    def __repr__(self):
        return f"<WebFluxerGuildAction #{self.id} {self.guild_id} {self.action_type} {self.status}>"



class WebFluxerGuildSettings(Base):
    """
    Per-guild configuration for the Fluxer bot dashboard.
    Stores settings for all feature areas. Features not yet implemented in the bot
    can still be pre-configured here and will be applied when the bot is updated.
    """
    __tablename__ = 'web_fluxer_guild_settings'

    id = Column(Integer, primary_key=True, autoincrement=True)
    guild_id = Column(String(25), unique=True, nullable=False, index=True)
    guild_name = Column(String(100), nullable=True)

    # Guild metadata (synced from bot on join/ready)
    owner_id = Column(String(25), nullable=True)
    guild_icon_hash = Column(String(255), nullable=True)
    member_count = Column(Integer, nullable=False, default=0, server_default='0')
    online_count = Column(Integer, nullable=False, default=0, server_default='0')
    cached_channels = Column(Text, nullable=True)   # JSON array of {id, name, type, category_name}
    cached_emojis = Column(Text, nullable=True)     # JSON array of {id, name, animated}
    cached_members = Column(Text, nullable=True)    # JSON array of {id, username, display_name, avatar, roles}
    bot_present = Column(SmallInteger, nullable=False, default=1, server_default='1')
    left_at = Column(BigInteger, nullable=True)
    joined_at = Column(BigInteger, nullable=True)

    # Network flags (admin-set)
    is_vip = Column(SmallInteger, nullable=False, default=0, server_default='0')
    discovery_enabled = Column(SmallInteger, nullable=False, default=0, server_default='0')
    audit_logging_enabled = Column(SmallInteger, nullable=False, default=0, server_default='0')
    audit_log_channel_id = Column(String(32), nullable=True)
    anti_raid_enabled = Column(SmallInteger, nullable=False, default=0, server_default='0')
    verification_enabled = Column(SmallInteger, nullable=False, default=0, server_default='0')

    # XP & Leveling (implemented in cogs/xp.py)
    xp_enabled = Column(SmallInteger, nullable=False, default=1, server_default='1')
    xp_per_message = Column(Integer, nullable=False, default=2, server_default='2')
    xp_per_reaction = Column(Integer, nullable=False, default=1, server_default='1')
    xp_per_voice_minute = Column(Integer, nullable=False, default=1, server_default='1')
    xp_cooldown_secs = Column(Integer, nullable=False, default=60, server_default='60')
    xp_media_cooldown_secs = Column(Integer, nullable=False, default=60, server_default='60')
    xp_reaction_cooldown_secs = Column(Integer, nullable=False, default=60, server_default='60')
    xp_ignored_channels = Column(Text, nullable=True)   # JSON list of channel IDs

    # Level-Up Messages
    level_up_enabled = Column(SmallInteger, nullable=False, default=0, server_default='0')
    level_up_channel_id = Column(String(25), nullable=True)      # null = send in same channel as triggering message
    level_up_destination = Column(String(20), nullable=False, default='current', server_default='current')  # current|channel|dm|none
    level_up_message = Column(Text, nullable=True)               # null = use default template

    # Moderation (implemented in cogs/moderation.py)
    mod_log_channel_id = Column(String(25), nullable=True)
    warn_threshold = Column(Integer, nullable=False, default=3, server_default='3')
    auto_ban_after_warns = Column(SmallInteger, nullable=False, default=0, server_default='0')

    # LFG (implemented in cogs/lfg.py)
    lfg_channel_id = Column(String(25), nullable=True)

    # Welcome Messages (bot update required)
    welcome_channel_id = Column(String(25), nullable=True)
    welcome_message = Column(Text, nullable=True)
    goodbye_channel_id = Column(String(25), nullable=True)
    goodbye_message = Column(Text, nullable=True)

    # General settings
    bot_prefix = Column(String(10), nullable=False, default='!', server_default='!')
    language = Column(String(10), nullable=False, default='en', server_default='en')
    timezone = Column(String(50), nullable=False, default='UTC', server_default='UTC')
    token_name = Column(String(50), nullable=False, default='Hero Tokens', server_default='Hero Tokens')
    token_emoji = Column(String(20), nullable=False, default=':coin:', server_default=':coin:')

    # Member management
    role_persistence_enabled = Column(SmallInteger, nullable=False, default=0, server_default='0')
    admin_roles = Column(Text, nullable=True)           # JSON list of role IDs
    channel_notify_channel_id = Column(String(25), nullable=True)
    temp_voice_category_ids = Column(Text, nullable=True)  # JSON list of category IDs

    # XP source toggles
    track_messages = Column(SmallInteger, nullable=False, default=1, server_default='1')
    track_media = Column(SmallInteger, nullable=False, default=1, server_default='1')
    track_reactions = Column(SmallInteger, nullable=False, default=1, server_default='1')
    track_voice = Column(SmallInteger, nullable=False, default=1, server_default='1')
    track_gaming = Column(SmallInteger, nullable=False, default=0, server_default='0')
    xp_per_media = Column(Integer, nullable=False, default=3, server_default='3')
    xp_per_gaming_hour = Column(Integer, nullable=False, default=10, server_default='10')

    # Flair Sync (opt-in - admin must enable before flair roles are created in this guild)
    flair_sync_enabled = Column(SmallInteger, nullable=False, default=0, server_default='0')

    # Creator Discovery / Spotlight (all settings as JSON blob)
    creator_discovery_json = Column(Text, nullable=True)   # JSON: enabled, channels, intervals, COTW/COTM, etc.

    # Community Spotlight (Most Helpful nominations + announcements)
    spotlight_channel_id = Column(String(25), nullable=True)        # Channel for nomination polls + winner announcements

    # Game Discovery (implemented in cogs/discovery.py)
    game_discovery_enabled = Column(SmallInteger, nullable=False, default=0, server_default='0')
    game_discovery_channel_id = Column(String(25), nullable=True)   # Channel to post new-game announcements
    game_discovery_ping_role_id = Column(String(25), nullable=True) # Optional role to ping on announcement
    game_check_interval_hours = Column(Integer, nullable=False, default=24, server_default='24')
    last_game_check_at = Column(BigInteger, nullable=True)          # Unix epoch of last IGDB check

    created_at = Column(BigInteger, nullable=False)
    updated_at = Column(BigInteger, nullable=False)

    def __repr__(self):
        return f"<WebFluxerGuildSettings guild={self.guild_id}>"



class WebFluxerLevelRole(Base):
    """Per-guild level role rewards: when a member reaches `level_required` they get the role."""
    __tablename__ = 'web_fluxer_level_roles'

    id = Column(Integer, primary_key=True, autoincrement=True)
    guild_id = Column(String(32), nullable=False)
    level_required = Column(Integer, nullable=False)
    role_id = Column(String(32), nullable=False)
    role_name = Column(String(200), nullable=False, default='')
    remove_previous = Column(Integer, nullable=False, default=0)
    created_at = Column(BigInteger, nullable=False, default=lambda: int(time.time()))

    __table_args__ = (
        UniqueConstraint('guild_id', 'level_required', name='uq_fluxer_level_role'),
        Index('idx_fluxer_lr_guild', 'guild_id'),
    )



class WebFluxerXpBoostEvent(Base):
    """Timed XP multiplier events for a Fluxer guild. Bot reads these to scale XP awards."""
    __tablename__ = 'web_fluxer_xp_boost_events'

    id = Column(Integer, primary_key=True, autoincrement=True)
    guild_id = Column(String(32), nullable=False)
    name = Column(String(100), nullable=False)
    multiplier = Column(Integer, nullable=False, default=2)       # e.g. 2 = 2x XP
    is_active = Column(SmallInteger, nullable=False, default=0, server_default='0')
    start_time = Column(BigInteger, nullable=True)                # Unix epoch, null = manual only
    end_time = Column(BigInteger, nullable=True)                  # Unix epoch, null = no auto-expiry
    created_at = Column(BigInteger, nullable=False, default=lambda: int(time.time()))
    created_by = Column(Integer, nullable=True)                   # web_users.id of creator

    __table_args__ = (
        Index('idx_fluxer_boost_guild', 'guild_id'),
        Index('idx_fluxer_boost_active', 'guild_id', 'is_active'),
    )



class WebFluxerStreamerSub(Base):
    """
    A Fluxer guild's subscription to a specific streamer's live alerts.
    When the streamer goes live on Twitch or YouTube the bot will post an embed
    to `notify_channel_id` in that guild.

    Deduplication: is_live / last_notified_at prevent double-pinging on the same stream session.
    """
    __tablename__ = 'web_fluxer_streamer_subs'

    id = Column(Integer, primary_key=True, autoincrement=True)
    guild_id = Column(String(25), nullable=False, index=True)
    # 'twitch' or 'youtube'
    streamer_platform = Column(String(20), nullable=False)
    # The username/channel handle as entered (e.g. "shroud" or "UCxxxxxx")
    streamer_handle = Column(String(100), nullable=False)
    # Optional display name override (e.g. "Shroud") - shown in embed
    streamer_display_name = Column(String(100), nullable=True)
    # Fluxer channel ID to post the live alert into
    notify_channel_id = Column(String(25), nullable=False)
    # Optional custom message prepended before the embed (supports {streamer}, {title}, {url})
    custom_message = Column(String(500), nullable=True)
    # Whether this sub is active
    is_active = Column(SmallInteger, nullable=False, default=1, server_default='1')
    # Dedupe: 1 while the streamer is currently live (cleared on offline)
    is_currently_live = Column(SmallInteger, nullable=False, default=0, server_default='0')
    # Unix timestamp of the last live notification sent (to avoid re-pinging same stream)
    last_notified_at = Column(BigInteger, nullable=True)
    created_at = Column(BigInteger, nullable=False, default=lambda: int(time.time()))
    updated_at = Column(BigInteger, nullable=False, default=lambda: int(time.time()))

    __table_args__ = (
        # One subscription per guild+platform+handle
        UniqueConstraint('guild_id', 'streamer_platform', 'streamer_handle',
                         name='uq_fluxer_streamer_sub'),
        Index('idx_fluxer_streamer_sub_guild', 'guild_id'),
        Index('idx_fluxer_streamer_sub_active', 'is_active'),
    )

    def __repr__(self):
        return f"<WebFluxerStreamerSub guild={self.guild_id} {self.streamer_platform}:{self.streamer_handle}>"



class WebFluxerLfgGame(Base):
    """Games that can be used for LFG in a Fluxer guild."""
    __tablename__ = 'web_fluxer_lfg_games'

    id = Column(Integer, primary_key=True, autoincrement=True)
    guild_id = Column(String(32), nullable=False, index=True)
    name = Column(String(100), nullable=False)
    igdb_id = Column(String(20), nullable=True)         # IGDB game ID (null if custom)
    game_short = Column(String(20), nullable=True)       # short code for bot commands
    platforms = Column(Text, nullable=True)              # comma-separated platform names
    emoji = Column(String(100), nullable=True)
    cover_url = Column(String(500), nullable=True)       # IGDB cover art URL
    channel_id = Column(String(32), nullable=True)       # per-game LFG channel override
    notify_role_id = Column(String(32), nullable=True)   # role to @mention on new group
    max_group_size = Column(Integer, default=5)
    auto_archive_hours = Column(Integer, default=24)     # thread auto-archive duration
    has_roles = Column(Integer, default=0)               # 1 = Tank/Healer/DPS/Support
    tank_slots = Column(Integer, default=0)
    healer_slots = Column(Integer, default=0)
    dps_slots = Column(Integer, default=0)
    support_slots = Column(Integer, default=0)
    require_rank = Column(Integer, default=0)            # 1 = require rank/level input
    rank_label = Column(String(50), nullable=True)       # e.g. "Hunter Rank", "Power Level"
    rank_min = Column(Integer, nullable=True)
    rank_max = Column(Integer, nullable=True)
    is_custom_game = Column(Integer, default=0)          # 1 = custom (not from IGDB)
    enabled = Column(Integer, default=1)                 # 0 = disabled but not deleted
    options_json = Column(Text, nullable=True)           # JSON: [{name, choices: [{label, role_tag}]}]
    receive_network_lfg = Column(Integer, default=0)     # 1 = receive network LFG broadcasts for this game
    is_active = Column(Integer, default=1)               # 0 = soft-deleted
    created_at = Column(BigInteger, default=0)

    __table_args__ = (
        Index('idx_fluxer_lfg_game_guild', 'guild_id', 'is_active'),
    )

    def __repr__(self):
        return f"<WebFluxerLfgGame {self.name} guild={self.guild_id}>"



class WebFluxerLfgGroup(Base):
    """An active LFG group in a Fluxer guild."""
    __tablename__ = 'web_fluxer_lfg_groups'

    id = Column(Integer, primary_key=True, autoincrement=True)
    guild_id = Column(String(32), nullable=False, index=True)
    game_id = Column(Integer, nullable=True)  # FK to web_fluxer_lfg_games.id
    game_name = Column(String(100), nullable=False)
    title = Column(String(200), nullable=True)
    description = Column(Text, nullable=True)
    max_size = Column(Integer, default=5)
    current_size = Column(Integer, default=1)
    creator_fluxer_id = Column(String(32), nullable=True)
    creator_web_user_id = Column(Integer, nullable=True)
    creator_name = Column(String(100), nullable=True)
    scheduled_time = Column(BigInteger, nullable=True)
    recurrence = Column(String(20), default='none')          # none, daily, weekly, monthly
    publish_override = Column(Integer, nullable=True)        # NULL=follow guild, 0=private, 1=public
    discord_message_id = Column(String(32), nullable=True)
    channel_id = Column(String(32), nullable=True)
    status = Column(String(20), default='open')  # open, full, closed
    created_at = Column(BigInteger, default=0)
    closed_at = Column(BigInteger, nullable=True)
    tanks_needed = Column(Integer, default=0)
    healers_needed = Column(Integer, default=0)
    dps_needed = Column(Integer, default=0)
    support_needed = Column(Integer, default=0)
    enforce_role_limits = Column(Integer, default=1)
    role_schema = Column(Text, nullable=True)  # JSON array of 4 slot dicts
    server_invite_link = Column(String(500), nullable=True)

    __table_args__ = (
        Index('idx_fluxer_lfg_group_guild_status', 'guild_id', 'status'),
        Index('idx_fluxer_lfg_group_created', 'guild_id', 'created_at'),
    )

    def __repr__(self):
        return f"<WebFluxerLfgGroup {self.game_name!r} status={self.status} guild={self.guild_id}>"



class WebFluxerLfgMember(Base):
    """A member in a Fluxer LFG group."""
    __tablename__ = 'web_fluxer_lfg_members'

    id = Column(Integer, primary_key=True, autoincrement=True)
    group_id = Column(Integer, nullable=False, index=True)
    fluxer_user_id = Column(String(32), nullable=True)
    web_user_id = Column(Integer, nullable=True)
    username = Column(String(100), nullable=True)
    role = Column(String(20), nullable=True)  # tank, healer, dps, support, member
    selections_json = Column(Text, nullable=True)  # JSON: {class: 'Mage', spec: 'Frost'}
    is_creator = Column(Integer, default=0)
    joined_at = Column(BigInteger, default=0)
    left_at = Column(BigInteger, nullable=True)

    __table_args__ = (
        Index('idx_fluxer_lfg_member_user', 'fluxer_user_id'),
        Index('idx_fluxer_lfg_member_web', 'web_user_id'),
    )

    def __repr__(self):
        return f"<WebFluxerLfgMember group={self.group_id} user={self.fluxer_user_id or self.web_user_id}>"



class WebFluxerWelcomeConfig(Base):
    """Welcome/goodbye message configuration per Fluxer guild."""
    __tablename__ = 'web_fluxer_welcome_config'

    id = Column(Integer, primary_key=True, autoincrement=True)
    guild_id = Column(String(32), nullable=False, unique=True)
    enabled = Column(Integer, default=0)
    welcome_channel_id = Column(String(32), nullable=True)
    welcome_message = Column(Text, nullable=True)
    welcome_embed_enabled = Column(Integer, default=0)
    welcome_embed_title = Column(String(200), nullable=True)
    welcome_embed_color = Column(String(10), nullable=True)
    welcome_embed_footer = Column(String(300), nullable=True)
    welcome_embed_thumbnail = Column(Integer, default=0)
    dm_enabled = Column(Integer, default=0)
    dm_message = Column(Text, nullable=True)
    goodbye_enabled = Column(Integer, default=0)
    goodbye_channel_id = Column(String(32), nullable=True)
    goodbye_message = Column(Text, nullable=True)
    auto_role_id = Column(String(32), nullable=True)
    updated_at = Column(BigInteger, default=0)

    def __repr__(self):
        return f"<WebFluxerWelcomeConfig guild={self.guild_id} enabled={self.enabled}>"



class WebFluxerReactionRole(Base):
    """A reaction role menu in a Fluxer guild."""
    __tablename__ = 'web_fluxer_reaction_roles'

    id = Column(Integer, primary_key=True, autoincrement=True)
    guild_id = Column(String(32), nullable=False, index=True)
    channel_id = Column(String(32), nullable=False)
    message_id = Column(String(32), nullable=True)  # set by bot after posting
    title = Column(String(200), nullable=True)
    description = Column(Text, nullable=True)
    mappings_json = Column(Text, nullable=True)  # JSON: [{emoji, role_id, role_name, label}]
    mention_role_id = Column(String(32), nullable=True)  # role to ping when posting the menu
    is_exclusive = Column(Integer, default=0)  # 1 = only one role at a time
    created_at = Column(BigInteger, default=0)
    updated_at = Column(BigInteger, default=0)

    __table_args__ = (
        Index('idx_fluxer_react_role_guild', 'guild_id'),
        Index('idx_fluxer_react_role_msg', 'message_id'),
    )

    def __repr__(self):
        return f"<WebFluxerReactionRole guild={self.guild_id} msg={self.message_id}>"



class WebFluxerRaffle(Base):
    """A raffle in a Fluxer guild."""
    __tablename__ = 'web_fluxer_raffles'

    id = Column(Integer, primary_key=True, autoincrement=True)
    guild_id = Column(String(32), nullable=False, index=True)
    title = Column(String(200), nullable=False)
    description = Column(Text, nullable=True)
    prize = Column(String(300), nullable=True)
    channel_id = Column(String(32), nullable=True)
    message_id = Column(String(32), nullable=True)
    max_winners = Column(Integer, default=1)
    ticket_cost_hp = Column(Integer, default=0)  # 0 = free entry
    max_entries_per_user = Column(Integer, default=1)
    winners_json = Column(Text, nullable=True)  # JSON list of winner user IDs
    status = Column(String(20), default='pending')  # pending, active, ended
    starts_at = Column(BigInteger, nullable=True)
    ends_at = Column(BigInteger, nullable=True)
    created_by = Column(Integer, nullable=True)  # web_user_id
    created_at = Column(BigInteger, default=0)

    __table_args__ = (
        Index('idx_fluxer_raffle_guild_status', 'guild_id', 'status'),
    )

    def __repr__(self):
        return f"<WebFluxerRaffle {self.title!r} guild={self.guild_id} status={self.status}>"



class WebFluxerRaffleEntry(Base):
    """An entry in a Fluxer guild raffle."""
    __tablename__ = 'web_fluxer_raffle_entries'

    id = Column(Integer, primary_key=True, autoincrement=True)
    raffle_id = Column(Integer, nullable=False, index=True)
    web_user_id = Column(Integer, nullable=True)
    fluxer_user_id = Column(String(32), nullable=True)
    username = Column(String(100), nullable=True)
    ticket_count = Column(Integer, default=1)
    entered_at = Column(BigInteger, default=0)

    __table_args__ = (
        Index('idx_fluxer_raffle_entry_user', 'raffle_id', 'web_user_id'),
    )

    def __repr__(self):
        return f"<WebFluxerRaffleEntry raffle={self.raffle_id} user={self.web_user_id or self.fluxer_user_id}>"



class WebFluxerModWarning(Base):
    """A moderation warning issued in a Fluxer guild."""
    __tablename__ = 'web_fluxer_mod_warnings'

    id = Column(Integer, primary_key=True, autoincrement=True)
    guild_id = Column(String(32), nullable=False, index=True)
    target_user_id = Column(String(32), nullable=False)
    target_username = Column(String(100), nullable=True)
    moderator_user_id = Column(String(32), nullable=True)
    moderator_username = Column(String(100), nullable=True)
    reason = Column(Text, nullable=True)
    severity = Column(Integer, default=1)  # 1-3
    is_active = Column(Integer, default=1)
    pardoned_at = Column(BigInteger, nullable=True)
    created_at = Column(BigInteger, default=0)

    __table_args__ = (
        Index('idx_fluxer_mod_warn_guild_user', 'guild_id', 'target_user_id'),
        Index('idx_fluxer_mod_warn_guild_active', 'guild_id', 'is_active'),
    )

    def __repr__(self):
        return f"<WebFluxerModWarning guild={self.guild_id} target={self.target_user_id} severity={self.severity}>"



class WebFluxerVerificationConfig(Base):
    """Verification settings for a Fluxer guild."""
    __tablename__ = 'web_fluxer_verification_config'

    id = Column(Integer, primary_key=True, autoincrement=True)
    guild_id = Column(String(32), nullable=False, unique=True)
    verification_type = Column(String(20), default='none')  # none, button, age
    verification_channel_id = Column(String(32), nullable=True)
    verified_role_id = Column(String(32), nullable=True)
    account_age_days = Column(Integer, default=7)
    verified_message = Column(Text, nullable=True)
    failed_message = Column(Text, nullable=True)
    updated_at = Column(BigInteger, default=0)

    def __repr__(self):
        return f"<WebFluxerVerificationConfig guild={self.guild_id} type={self.verification_type}>"



class WebFluxerRssFeed(Base):
    """An RSS feed subscription for a Fluxer guild."""
    __tablename__ = 'web_fluxer_rss_feeds'

    id = Column(Integer, primary_key=True, autoincrement=True)
    guild_id = Column(String(32), nullable=False, index=True)
    url = Column(String(500), nullable=False)
    label = Column(String(200), nullable=True)
    channel_id = Column(String(32), nullable=False)
    channel_name = Column(String(100), nullable=True)
    ping_role_id = Column(String(32), nullable=True)
    poll_interval_minutes = Column(Integer, nullable=False, default=15, server_default='15')
    max_age_days = Column(Integer, nullable=True, default=None)
    category_filter_mode = Column(String(20), nullable=False, default='none', server_default='none')
    category_filters = Column(Text, nullable=True)   # JSON array
    embed_config = Column(Text, nullable=True)        # JSON object
    last_checked_at = Column(BigInteger, nullable=True)
    last_entry_id = Column(String(200), nullable=True)
    consecutive_failures = Column(Integer, nullable=False, default=0, server_default='0')
    last_error = Column(String(500), nullable=True)
    enabled = Column(Integer, nullable=False, default=1, server_default='1')
    is_active = Column(Integer, default=1)
    created_at = Column(BigInteger, default=0)

    __table_args__ = (
        Index('idx_fluxer_rss_guild_active', 'guild_id', 'is_active'),
    )

    def __repr__(self):
        return f"<WebFluxerRssFeed guild={self.guild_id} url={self.url[:50]}>"



class WebFluxerRssArticle(Base):
    """A posted RSS article stored for the member portal articles viewer."""
    __tablename__ = 'web_fluxer_rss_articles'

    id = Column(Integer, primary_key=True, autoincrement=True)
    feed_id = Column(Integer, nullable=False, index=True)
    guild_id = Column(String(32), nullable=False)
    entry_guid = Column(String(500), nullable=False)
    entry_link = Column(String(500), nullable=True)
    entry_title = Column(String(500), nullable=True)
    entry_summary = Column(Text, nullable=True)
    entry_author = Column(String(256), nullable=True)
    entry_thumbnail = Column(String(500), nullable=True)
    entry_categories = Column(Text, nullable=True)   # JSON array
    feed_label = Column(String(200), nullable=True)
    published_at = Column(BigInteger, nullable=True)
    posted_at = Column(BigInteger, nullable=False, default=lambda: int(__import__('time').time()))

    __table_args__ = (
        Index('idx_fluxer_rss_article_guild', 'guild_id', 'posted_at'),
        Index('idx_fluxer_rss_article_feed', 'feed_id'),
        UniqueConstraint('feed_id', 'entry_guid', name='uq_fluxer_rss_article_guid'),
    )

    def __repr__(self):
        return f"<WebFluxerRssArticle feed={self.feed_id} title={str(self.entry_title or '')[:40]}>"



class WebFluxerLfgAttendance(Base):
    """Attendance record for a member in a Fluxer LFG group."""
    __tablename__ = 'web_fluxer_lfg_attendance'

    id = Column(Integer, primary_key=True, autoincrement=True)
    guild_id = Column(String(32), nullable=False, index=True)
    group_id = Column(Integer, nullable=False, index=True)   # FK to web_fluxer_lfg_groups
    fluxer_user_id = Column(String(32), nullable=True)
    web_user_id = Column(Integer, nullable=True)
    display_name = Column(String(100), nullable=True)
    # Status: pending, confirmed, showed, no_show, late, cancelled, pardoned
    status = Column(String(20), default='pending', nullable=False)
    selections_json = Column(Text, nullable=True)             # {class, role, rank, etc.}
    created_at = Column(BigInteger, default=0)
    updated_at = Column(BigInteger, default=0)

    __table_args__ = (
        Index('idx_fluxer_attend_group', 'group_id'),
        Index('idx_fluxer_attend_user', 'guild_id', 'fluxer_user_id'),
        Index('idx_fluxer_attend_guild_status', 'guild_id', 'status'),
    )

    def __repr__(self):
        return f"<WebFluxerLfgAttendance group={self.group_id} user={self.fluxer_user_id} status={self.status}>"



class WebFluxerLfgMemberStats(Base):
    """Aggregated LFG attendance stats per member per guild."""
    __tablename__ = 'web_fluxer_lfg_member_stats'

    id = Column(Integer, primary_key=True, autoincrement=True)
    guild_id = Column(String(32), nullable=False, index=True)
    fluxer_user_id = Column(String(32), nullable=False)
    web_user_id = Column(Integer, nullable=True)
    display_name = Column(String(100), nullable=True)
    total_signups = Column(Integer, default=0)
    showed_count = Column(Integer, default=0)
    no_show_count = Column(Integer, default=0)
    late_count = Column(Integer, default=0)
    cancelled_count = Column(Integer, default=0)
    pardoned_count = Column(Integer, default=0)
    # reliability_score = 0-100 (showed / (showed + no_show + late) * 100)
    reliability_score = Column(Integer, default=100)
    is_blacklisted = Column(Integer, default=0)
    blacklist_reason = Column(Text, nullable=True)
    blacklisted_at = Column(BigInteger, nullable=True)
    global_pardon_at = Column(BigInteger, nullable=True)  # last time stats were reset
    updated_at = Column(BigInteger, default=0)

    __table_args__ = (
        Index('idx_fluxer_lfg_stats_guild_user', 'guild_id', 'fluxer_user_id', unique=True),
    )

    def __repr__(self):
        return f"<WebFluxerLfgMemberStats guild={self.guild_id} user={self.fluxer_user_id} rel={self.reliability_score}>"



class WebFluxerLfgConfig(Base):
    """Guild-level LFG attendance configuration."""
    __tablename__ = 'web_fluxer_lfg_config'

    id = Column(Integer, primary_key=True, autoincrement=True)
    guild_id = Column(String(32), nullable=False, unique=True)
    attendance_enabled = Column(Integer, default=0)         # opt-in
    require_confirmation = Column(Integer, default=0)       # require confirm before showing
    auto_noshow_hours = Column(Integer, default=1)          # hours after start -> auto no-show
    warn_at_reliability = Column(Integer, default=50)       # warn when below this %
    min_required_score = Column(Integer, default=0)         # min % to join groups
    auto_blacklist_noshow = Column(Integer, default=0)      # 0=disabled
    publish_to_network = Column(Integer, default=0)         # 1 = show groups on /ql/fluxer/lfg/
    updated_at = Column(BigInteger, default=0)

    def __repr__(self):
        return f"<WebFluxerLfgConfig guild={self.guild_id} attendance={self.attendance_enabled}>"



class WebFluxerGuildFlair(Base):
    """Per-guild flair settings. Auto-populated from web_flairs on first admin view."""
    __tablename__ = 'web_fluxer_guild_flairs'

    id = Column(Integer, primary_key=True, autoincrement=True)
    guild_id = Column(String(32), nullable=False)
    flair_id = Column(Integer, nullable=True)    # None for guild-custom flairs
    flair_name = Column(String(100), nullable=False)
    flair_type = Column(String(20), default='normal')  # normal/seasonal/custom
    emoji = Column(String(20), default='')
    enabled = Column(Integer, default=1)
    admin_only = Column(Integer, default=0)      # 1 = admin-assign only, hidden from member store
    hp_cost = Column(Integer, default=0)         # 0 = free (purchasable), use positive int for cost
    display_order = Column(Integer, default=0)
    created_at = Column(BigInteger, nullable=False, default=lambda: int(time.time()))

    __table_args__ = (
        Index('idx_fluxer_guild_flair_guild', 'guild_id'),
    )

    def __repr__(self):
        return f"<WebFluxerGuildFlair guild={self.guild_id} flair={self.flair_name} type={self.flair_type}>"



class WebFluxerMemberFlair(Base):
    """Tracks which guild flairs a member owns and which is currently equipped, per guild."""
    __tablename__ = 'web_fluxer_member_flairs'

    id = Column(Integer, primary_key=True, autoincrement=True)
    guild_id = Column(String(32), nullable=False)
    web_user_id = Column(Integer, nullable=False)
    guild_flair_id = Column(Integer, nullable=False)   # FK to web_fluxer_guild_flairs.id
    equipped = Column(Integer, default=0)               # 1 = currently active for this guild
    bought_at = Column(BigInteger, nullable=False, default=lambda: int(time.time()))

    __table_args__ = (
        Index('idx_fluxer_member_flair_guild_user', 'guild_id', 'web_user_id'),
        UniqueConstraint('guild_id', 'web_user_id', 'guild_flair_id',
                         name='uq_fluxer_member_flair'),
    )

    def __repr__(self):
        return f"<WebFluxerMemberFlair guild={self.guild_id} user={self.web_user_id} flair={self.guild_flair_id}>"



class WebFluxerGameSearchConfig(Base):
    """IGDB-based game search configs for a Fluxer guild (mirrors Discord GameSearchConfig)."""
    __tablename__ = 'web_fluxer_game_search_configs'

    id = Column(Integer, primary_key=True, autoincrement=True)
    guild_id = Column(String(32), nullable=False, index=True)
    name = Column(String(100), nullable=False)        # e.g. "Souls-like RPGs"
    enabled = Column(Integer, default=1)              # 1 = active

    # IGDB filters (JSON arrays stored as Text)
    genres = Column(Text, nullable=True)              # JSON array of genre names
    themes = Column(Text, nullable=True)              # JSON array of theme names
    keywords = Column(Text, nullable=True)            # JSON array of IGDB keyword names
    game_modes = Column(Text, nullable=True)          # JSON array of mode names
    platforms = Column(Text, nullable=True)           # JSON array of platform names

    # Quality filters
    min_hype = Column(Integer, nullable=True)         # minimum IGDB hype score
    min_rating = Column(Float, nullable=True)         # minimum IGDB rating

    # Announcement window
    days_ahead = Column(Integer, default=30)          # how far ahead to surface games

    # Visibility
    show_on_website = Column(Integer, default=1)      # 1 = public to members portal

    # Timestamps
    created_at = Column(BigInteger, default=lambda: int(time.time()))
    updated_at = Column(BigInteger, default=lambda: int(time.time()))

    __table_args__ = (
        Index('idx_fluxer_game_search_guild', 'guild_id'),
        Index('idx_fluxer_game_search_enabled', 'guild_id', 'enabled'),
    )

    def __repr__(self):
        return f"<WebFluxerGameSearchConfig guild={self.guild_id} name={self.name}>"



class WebFluxerFoundGame(Base):
    """Cache of IGDB games surfaced by discovery checks for a Fluxer guild."""
    __tablename__ = 'web_fluxer_found_games'

    id = Column(Integer, primary_key=True, autoincrement=True)
    guild_id = Column(String(32), nullable=False, index=True)

    # Game identification
    igdb_id = Column(Integer, nullable=False)
    igdb_slug = Column(String(255), nullable=True)
    game_name = Column(String(255), nullable=False)

    # Game details
    release_date = Column(BigInteger, nullable=True)  # Unix timestamp
    summary = Column(Text, nullable=True)
    genres = Column(Text, nullable=True)              # JSON array
    themes = Column(Text, nullable=True)              # JSON array
    keywords = Column(Text, nullable=True)            # JSON array
    game_modes = Column(Text, nullable=True)          # JSON array
    platforms_json = Column(Text, nullable=True)      # JSON array (avoids clash with 'platforms')

    # Media & links
    cover_url = Column(String(500), nullable=True)
    igdb_url = Column(String(500), nullable=True)
    steam_url = Column(String(500), nullable=True)

    # Quality metrics
    hypes = Column(Integer, nullable=True)
    rating = Column(Float, nullable=True)

    # Discovery metadata
    search_config_id = Column(Integer, nullable=True)  # FK to WebFluxerGameSearchConfig.id
    search_config_name = Column(String(100), nullable=True)
    found_at = Column(BigInteger, nullable=False, default=lambda: int(time.time()))
    check_id = Column(String(50), nullable=True)      # unique ID per check run

    __table_args__ = (
        Index('idx_fluxer_found_game_guild', 'guild_id'),
        Index('idx_fluxer_found_game_igdb', 'guild_id', 'igdb_id'),
        Index('idx_fluxer_found_game_search', 'guild_id', 'search_config_id'),
        Index('idx_fluxer_found_game_check', 'guild_id', 'check_id'),
    )

    def __repr__(self):
        return f"<WebFluxerFoundGame {self.game_name} guild={self.guild_id}>"



class WebFluxerGuildTemplate(Base):
    """Saved channel or role templates for a Fluxer guild."""
    __tablename__ = 'web_fluxer_guild_templates'

    id = Column(Integer, primary_key=True, autoincrement=True)
    guild_id = Column(String(32), nullable=False)
    template_type = Column(String(10), nullable=False)  # 'channels' or 'roles'
    name = Column(String(100), nullable=False)
    description = Column(String(500), nullable=True)
    template_data = Column(Text, nullable=False)        # JSON
    use_count = Column(Integer, default=0)
    created_by = Column(Integer, nullable=True)         # web_user id
    created_at = Column(BigInteger, nullable=False, default=lambda: int(time.time()))
    updated_at = Column(BigInteger, nullable=False, default=lambda: int(time.time()))

    __table_args__ = (
        Index('idx_fluxer_template_guild', 'guild_id'),
        Index('idx_fluxer_template_type', 'guild_id', 'template_type'),
    )

    def __repr__(self):
        return f"<WebFluxerGuildTemplate {self.name} guild={self.guild_id} type={self.template_type}>"



class WebFluxerAnnouncedGame(Base):
    """
    Tracks which games have already been announced in a guild's discovery channel.
    Prevents re-announcing the same game on subsequent check runs.
    Mirrors WardenBot's AnnouncedGame model.
    """
    __tablename__ = 'web_fluxer_announced_games'

    id = Column(Integer, primary_key=True, autoincrement=True)
    guild_id = Column(String(32), nullable=False)
    igdb_id = Column(Integer, nullable=False)
    igdb_slug = Column(String(255), nullable=True)
    steam_id = Column(Integer, nullable=True)
    game_name = Column(String(255), nullable=False)
    release_date = Column(BigInteger, nullable=True)
    genres = Column(Text, nullable=True)        # JSON list
    platforms = Column(Text, nullable=True)     # JSON list
    cover_url = Column(String(500), nullable=True)
    announced_at = Column(BigInteger, nullable=False, default=lambda: int(time.time()))
    announcement_message_id = Column(String(32), nullable=True)  # Fluxer message ID

    __table_args__ = (
        Index('idx_fluxer_announced_guild', 'guild_id'),
        Index('idx_fluxer_announced_igdb', 'guild_id', 'igdb_id'),
    )

    def __repr__(self):
        return f"<WebFluxerAnnouncedGame {self.game_name} guild={self.guild_id}>"

