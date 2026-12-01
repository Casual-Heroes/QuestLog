"""SQLAlchemy storage models owned by the FFXIV application."""

import time

from sqlalchemy import (
    BigInteger, Boolean, Column, ForeignKey, Index, Integer, String, Text,
    UniqueConstraint,
)

from app.models import Base


class WebFfxivCharacter(Base):
    """Lodestone character linked to a QuestLog account."""
    __tablename__ = 'web_ffxiv_characters'

    id             = Column(Integer, primary_key=True, autoincrement=True)
    user_id        = Column(Integer, ForeignKey('web_users.id'), nullable=False, index=True)
    lodestone_id   = Column(String(20), nullable=False, index=True)
    character_name = Column(String(100), nullable=False)
    world          = Column(String(50), nullable=False)
    datacenter     = Column(String(50), nullable=False)
    avatar_url     = Column(String(500), nullable=True)
    portrait_url   = Column(String(500), nullable=True)
    title          = Column(String(200), nullable=True)
    free_company   = Column(String(200), nullable=True)
    fc_tag         = Column(String(10), nullable=True)
    active_job     = Column(String(50), nullable=True)
    # Collection counts
    mount_count    = Column(Integer, default=0)
    minion_count   = Column(Integer, default=0)
    # Raw JSON snapshots from Lodestone scrape
    mounts_json       = Column(Text, nullable=True)
    minions_json      = Column(Text, nullable=True)
    jobs_json         = Column(Text, nullable=True)
    achievements_json = Column(Text, nullable=True)
    lodestone_profile_json = Column(Text, nullable=True)
    # Sync state
    last_synced_at = Column(BigInteger, nullable=True)
    sync_status    = Column(String(20), default='pending')  # pending, syncing, ok, error, private
    sync_error     = Column(String(500), nullable=True)
    is_primary     = Column(Boolean, default=True)
    created_at     = Column(BigInteger, nullable=False)
    updated_at     = Column(BigInteger, nullable=False)

    __table_args__ = (
        UniqueConstraint('user_id', 'lodestone_id', name='uq_user_character'),
    )

    def __repr__(self):
        return f"<WebFfxivCharacter {self.character_name}@{self.world}>"


class WebFfxivAchievementReward(Base):
    """Tracks which FFXIV achievements have already granted XP/Legacy to prevent double-award."""
    __tablename__ = 'web_ffxiv_achievement_rewards'

    id               = Column(Integer, primary_key=True, autoincrement=True)
    user_id          = Column(Integer, ForeignKey('web_users.id'), nullable=False, index=True)
    lodestone_id     = Column(String(20), nullable=False)
    achievement_key  = Column(String(100), nullable=False)
    achievement_name = Column(String(200), nullable=False)
    xp_awarded       = Column(Integer, default=0)
    legacy_awarded   = Column(Integer, default=0)
    awarded_at       = Column(BigInteger, nullable=False)

    __table_args__ = (
        UniqueConstraint('user_id', 'achievement_key', name='uq_user_achievement'),
    )

    def __repr__(self):
        return f"<WebFfxivAchievementReward user={self.user_id} ach={self.achievement_key}>"


class WebFfxivRelicProgress(Base):
    """Player-confirmed milestones for a linked character's specific relic."""
    __tablename__ = 'web_ffxiv_relic_progress'

    character_id = Column(Integer, ForeignKey('web_ffxiv_characters.id', ondelete='CASCADE'), primary_key=True)
    series = Column(String(32), primary_key=True)
    job = Column(String(4), primary_key=True)
    completed_stages = Column(Integer, nullable=False)


class WebFfxivItemName(Base):
    """Cache table for Lodestone mount/minion tooltip_hash -> name resolution."""
    __tablename__ = 'web_ffxiv_item_names'

    id = Column(Integer, primary_key=True, autoincrement=True)
    tooltip_hash = Column(String(64), nullable=False, unique=True)
    item_type = Column(String(10), nullable=False)  # 'mount' or 'minion'
    item_name = Column(String(255), nullable=False)
    collect_id = Column(Integer)
    lodestone_url = Column(String(512))
    created_at = Column(BigInteger, default=lambda: int(time.time()))

    def __repr__(self):
        return f"<WebFfxivItemName {self.item_type}:{self.item_name}>"

class WebFfxivGuide(Base):
    """Community-submitted FFXIV job guide."""
    __tablename__ = 'web_ffxiv_guides'

    id              = Column(Integer, primary_key=True, autoincrement=True)
    author_id       = Column(Integer, ForeignKey('web_users.id'), nullable=False, index=True)

    # Identity
    job_key         = Column(String(10), nullable=False, index=True)  # e.g. 'rdm', 'whm', 'pld'
    title           = Column(String(150), nullable=False)
    slug            = Column(String(180), nullable=False, unique=True, index=True)
    summary         = Column(String(300), nullable=True)   # shown on job hub card

    # Classification tags - JSON list e.g. ["Savage", "BiS", "Beginner"]
    tags            = Column(Text, nullable=True)

    # Patch version this guide targets
    patch_version   = Column(String(20), nullable=True)   # e.g. "7.1"

    # Blocks - ordered list of content blocks stored as JSON
    # Each block: {type: text|image|video|gear_table|rotation, content: ..., sort_order: int}
    blocks          = Column(Text, nullable=True)

    # Moderation
    is_published    = Column(Boolean, default=True,  nullable=False)
    is_hidden       = Column(Boolean, default=False, nullable=False)  # admin/mod hide
    is_pinned       = Column(Boolean, default=False, nullable=False)  # admin pin to top

    # Engagement
    view_count      = Column(Integer, default=0, nullable=False)
    like_count      = Column(Integer, default=0, nullable=False)
    comment_count   = Column(Integer, default=0, nullable=False)

    created_at      = Column(BigInteger, nullable=False)
    updated_at      = Column(BigInteger, nullable=False)

    __table_args__ = (
        Index('ix_ffxiv_guides_job_published', 'job_key', 'is_published', 'is_hidden'),
        Index('ix_ffxiv_guides_author', 'author_id'),
        Index('ix_ffxiv_guides_pinned', 'is_pinned'),
    )

    def __repr__(self):
        return f"<WebFfxivGuide id={self.id} job={self.job_key} title={self.title!r}>"

class WebFfxivGuideLike(Base):
    """Upvote on an FFXIV guide - one per user per guide."""
    __tablename__ = 'web_ffxiv_guide_likes'

    id         = Column(Integer, primary_key=True, autoincrement=True)
    guide_id   = Column(Integer, ForeignKey('web_ffxiv_guides.id'), nullable=False, index=True)
    user_id    = Column(Integer, ForeignKey('web_users.id'), nullable=False)
    created_at = Column(BigInteger, nullable=False)

    __table_args__ = (
        UniqueConstraint('guide_id', 'user_id', name='uq_ffxiv_guide_like'),
    )

class WebFfxivGuideComment(Base):
    """Comment on an FFXIV guide - supports one level of threading."""
    __tablename__ = 'web_ffxiv_guide_comments'

    id         = Column(Integer, primary_key=True, autoincrement=True)
    guide_id   = Column(Integer, ForeignKey('web_ffxiv_guides.id'), nullable=False, index=True)
    author_id  = Column(Integer, ForeignKey('web_users.id'), nullable=False, index=True)
    parent_id  = Column(Integer, ForeignKey('web_ffxiv_guide_comments.id'), nullable=True)
    body       = Column(Text, nullable=False)
    is_deleted = Column(Boolean, default=False, nullable=False)
    like_count = Column(Integer, default=0, nullable=False)
    created_at = Column(BigInteger, nullable=False)
    updated_at = Column(BigInteger, nullable=False)

    def __repr__(self):
        return f"<WebFfxivGuideComment id={self.id} guide={self.guide_id}>"

class WebFfxivGuideCommentLike(Base):
    """Like on an FFXIV guide comment."""
    __tablename__ = 'web_ffxiv_guide_comment_likes'

    id         = Column(Integer, primary_key=True, autoincrement=True)
    comment_id = Column(Integer, ForeignKey('web_ffxiv_guide_comments.id'), nullable=False, index=True)
    user_id    = Column(Integer, ForeignKey('web_users.id'), nullable=False)
    created_at = Column(BigInteger, nullable=False)

    __table_args__ = (
        UniqueConstraint('comment_id', 'user_id', name='uq_ffxiv_guide_comment_like'),
    )

class WebFfxivClear(Base):
    """Self-reported raid/content clear for FFXIV FC progression tracking."""
    __tablename__ = 'web_ffxiv_clears'

    id          = Column(Integer, primary_key=True, autoincrement=True)
    user_id     = Column(Integer, ForeignKey('web_users.id', ondelete='CASCADE'), nullable=False, index=True)
    content_key = Column(String(32), nullable=False)
    cleared_at  = Column(BigInteger, nullable=False)

    __table_args__ = (
        UniqueConstraint('user_id', 'content_key', name='uq_ffxiv_clear'),
    )

class WebFfxivDeepDungeonRun(Base):
    """A single deep dungeon run attempt logged by a user."""
    __tablename__ = 'web_ffxiv_dd_runs'

    id           = Column(Integer, primary_key=True, autoincrement=True)
    user_id      = Column(Integer, ForeignKey('web_users.id', ondelete='CASCADE'), nullable=False, index=True)
    dungeon      = Column(String(8), nullable=False)       # 'potd' | 'hoh' | 'eo'
    floor_start  = Column(Integer, nullable=False)         # 1, 21, or 51
    floor_end    = Column(Integer, nullable=False)         # floor reached when run ended
    kos          = Column(Integer, nullable=False, default=0)
    job          = Column(String(32), nullable=True)       # e.g. "Paladin"
    party_size   = Column(Integer, nullable=False, default=1)  # 1-4
    is_clear     = Column(Integer, nullable=False, default=0)  # 1 if reached max floor
    notes        = Column(String(256), nullable=True)
    run_at       = Column(BigInteger, nullable=False)      # Unix epoch

class WebFfxivDeepDungeonPB(Base):
    """Personal best record per user per dungeon - updated when a run beats it."""
    __tablename__ = 'web_ffxiv_dd_pb'

    id          = Column(Integer, primary_key=True, autoincrement=True)
    user_id     = Column(Integer, ForeignKey('web_users.id', ondelete='CASCADE'), nullable=False, index=True)
    dungeon     = Column(String(8), nullable=False)
    floor_end   = Column(Integer, nullable=False)
    kos         = Column(Integer, nullable=False, default=0)
    job         = Column(String(32), nullable=True)
    party_size  = Column(Integer, nullable=False, default=1)
    is_clear    = Column(Integer, nullable=False, default=0)
    run_at      = Column(BigInteger, nullable=False)

    __table_args__ = (
        UniqueConstraint('user_id', 'dungeon', name='uq_dd_pb'),
    )

class WebFfxivFieldOps(Base):
    """Self-reported field operations progression per user per zone."""
    __tablename__ = 'web_ffxiv_field_ops'

    id               = Column(Integer, primary_key=True, autoincrement=True)
    user_id          = Column(Integer, ForeignKey('web_users.id', ondelete='CASCADE'), nullable=False, index=True)
    zone             = Column(String(24), nullable=False)   # eureka_anemos/pagos/pyros/hydatos, bozja, occult_crescent
    # Eureka fields
    elemental_level  = Column(Integer, nullable=True)       # 1-60
    logos_actions    = Column(Integer, nullable=True)       # 0-56 (Pyros/Hydatos)
    # Bozja fields
    resistance_rank  = Column(Integer, nullable=True)       # 1-25
    mettle           = Column(BigInteger, nullable=True)    # 0-25,870,000
    ces_completed    = Column(Integer, nullable=True)       # count
    # Occult Crescent fields
    knowledge_level  = Column(Integer, nullable=True)       # 1-40
    phantom_unlocked = Column(Integer, nullable=True)       # 0-16
    phantom_mastered = Column(Integer, nullable=True)       # 0-16
    forked_clears    = Column(Integer, nullable=True)       # int
    # Shared
    relic_stage      = Column(String(64), nullable=True)    # human-readable stage name
    armor_stage      = Column(String(64), nullable=True)    # human-readable armor stage (Eureka only)
    updated_at       = Column(BigInteger, nullable=False)   # Unix epoch

    __table_args__ = (
        UniqueConstraint('user_id', 'zone', name='uq_field_ops'),
    )

class WebFfxivHuntReport(Base):
    __tablename__ = 'web_ffxiv_hunt_reports'

    id            = Column(Integer, primary_key=True, autoincrement=True)
    hunt_key      = Column(String(64), nullable=False, index=True)   # e.g. "srank_labarinthia_crystarium"
    reported_by   = Column(Integer, ForeignKey('web_users.id', ondelete='SET NULL'), nullable=True, index=True)
    dc            = Column(String(32), nullable=False)                # e.g. "Aether"
    world         = Column(String(32), nullable=False)                # e.g. "Cactuar"
    event_type    = Column(String(16), nullable=False)                # "kill" | "sight" | "pull"
    reported_at   = Column(BigInteger, nullable=False)                # Unix epoch
    notes         = Column(String(256), nullable=True)

    __table_args__ = (
        UniqueConstraint('hunt_key', 'world', name='uq_hunt_world'),
    )

class WebFfxivTriadCard(Base):
    """Triple Triad card ownership per user."""
    __tablename__ = 'web_ffxiv_triad_cards'

    id         = Column(Integer, primary_key=True, autoincrement=True)
    user_id    = Column(Integer, ForeignKey('web_users.id', ondelete='CASCADE'), nullable=False, index=True)
    card_id    = Column(Integer, nullable=False)          # FF Logs / XIVAPI card ID (from static data)
    obtained_at = Column(BigInteger, nullable=False)      # Unix epoch
    notes      = Column(String(256), nullable=True)

    __table_args__ = (
        UniqueConstraint('user_id', 'card_id', name='uq_triad_user_card'),
    )

class WebFfxivHuntSub(Base):
    """User subscription for FFXIV hunt/event notifications."""
    __tablename__ = 'web_ffxiv_hunt_subs'

    id              = Column(Integer, primary_key=True, autoincrement=True)
    user_id         = Column(Integer, ForeignKey('web_users.id', ondelete='CASCADE'), nullable=False, index=True)
    # What to watch: 'S', 'A', 'B', or a specific hunt_key like 'srank_labarinthia_crystarium'
    # Also supports event keys like 'fate_odin', 'eureka_nm_penthesilea'
    watch_key       = Column(String(128), nullable=False)   # 'S' | 'A' | 'all_events' | specific key
    # Which worlds (comma-separated) - empty = all worlds
    worlds          = Column(String(512), nullable=True)
    notify_site     = Column(Boolean, default=True, nullable=False)
    notify_fluxer   = Column(Boolean, default=False, nullable=False)
    created_at      = Column(BigInteger, nullable=False)

    __table_args__ = (
        UniqueConstraint('user_id', 'watch_key', name='uq_hunt_sub_user_key'),
    )

class WebFfxivTriadDeck(Base):
    """A saved Triple Triad deck belonging to a user."""
    __tablename__ = 'web_ffxiv_triad_decks'

    id         = Column(Integer, primary_key=True, autoincrement=True)
    user_id    = Column(Integer, ForeignKey('web_users.id', ondelete='CASCADE'), nullable=False, index=True)
    name       = Column(String(64), nullable=False)
    card_ids   = Column(Text, nullable=False)             # JSON array of 5 card_ids
    created_at = Column(BigInteger, nullable=False)
    updated_at = Column(BigInteger, nullable=False)

class WebFfxivApplication(Base):
    """FFXIV Free Company membership application."""
    __tablename__ = 'web_ffxiv_applications'

    id              = Column(Integer, primary_key=True, autoincrement=True)
    web_user_id     = Column(Integer, ForeignKey('web_users.id', ondelete='SET NULL'), nullable=True)
    # Character info
    character_name  = Column(String(100), nullable=False)
    home_world      = Column(String(50), nullable=False)
    main_job        = Column(String(50), nullable=False)
    alt_jobs        = Column(Text, nullable=True)           # JSON list of job names
    # Experience
    experience_level = Column(String(50), nullable=False)  # new/leveling/casual/savage/ultimate
    content_interests = Column(Text, nullable=True)        # JSON list
    # Availability
    availability    = Column(Text, nullable=True)          # JSON list of days
    # Essay questions
    why_join        = Column(Text, nullable=False)
    about_me        = Column(Text, nullable=True)
    referral        = Column(String(100), nullable=True)
    # Status
    status          = Column(String(20), nullable=False, default='pending')  # pending/approved/denied
    admin_notes     = Column(Text, nullable=True)
    submitted_at    = Column(BigInteger, nullable=False)
    reviewed_at     = Column(BigInteger, nullable=True)
    reviewed_by     = Column(Integer, nullable=True)

    __table_args__ = (
        Index('idx_ffxiv_app_user', 'web_user_id'),
        Index('idx_ffxiv_app_status', 'status'),
    )
