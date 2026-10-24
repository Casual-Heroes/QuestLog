"""Owner-scoped persistence for Drecq's Helldivers 2 hub."""

from sqlalchemy import BigInteger, Column, ForeignKey, Integer, String, Text

from app.models import Base


GEAR_FIELDS = (
    "armor", "helmet", "cape", "primary", "secondary", "support", "throwable",
)

WAR_STAT_FIELDS = (
    "enemy_kills", "terminid_kills", "automaton_kills", "illuminate_kills",
    "friendly_kills", "grenade_kills", "melee_kills", "eagle_kills", "deaths",
    "shots_fired", "shots_hit", "orbitals_used", "defensive_strats",
    "eagle_strats", "supply_strats", "objectives_done", "missions_played",
    "missions_won", "time_played", "samples", "total_xp",
)


class _OwnedRecord:
    id = Column(Integer, primary_key=True, autoincrement=True)
    owner_id = Column(
        Integer, ForeignKey("web_users.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    # Retains a Base44 identifier during a later Drecq data import.
    source_id = Column(String(128), nullable=True, unique=True)
    created_at = Column(BigInteger, nullable=False)
    updated_at = Column(BigInteger, nullable=False)


class _GearRecord:
    armor = Column(String(160), nullable=True)
    helmet = Column(String(160), nullable=True)
    cape = Column(String(160), nullable=True)
    primary = Column(String(160), nullable=True)
    secondary = Column(String(160), nullable=True)
    support = Column(String(160), nullable=True)
    throwable = Column(String(160), nullable=True)


class WebHelldiversCharacter(_OwnedRecord, _GearRecord, Base):
    __tablename__ = "web_hd2_characters"

    name = Column(String(100), nullable=False)
    level = Column(Integer, nullable=False, default=1)
    title = Column(String(100), nullable=True)
    notes = Column(Text, nullable=True)


class WebHelldiversLoadoutTemplate(_OwnedRecord, _GearRecord, Base):
    __tablename__ = "web_hd2_loadout_templates"

    name = Column(String(100), nullable=False)


class WebHelldiversDestroyer(_OwnedRecord, Base):
    __tablename__ = "web_hd2_destroyers"

    name = Column(String(120), nullable=False)
    captain = Column(String(100), nullable=True)
    unlocked_upgrades = Column(Text, nullable=False, default="[]")


class WebHelldiversWarRecord(_OwnedRecord, _GearRecord, Base):
    __tablename__ = "web_hd2_war_records"

    callsign = Column(String(100), nullable=False)
    character_id = Column(
        Integer, ForeignKey("web_hd2_characters.id", ondelete="SET NULL"),
        nullable=True,
    )
    character_source_id = Column(String(128), nullable=True)
    character_name = Column(String(100), nullable=True)
    level = Column(Integer, nullable=False, default=1)
    enemy_kills = Column(BigInteger, nullable=False, default=0)
    terminid_kills = Column(BigInteger, nullable=False, default=0)
    automaton_kills = Column(BigInteger, nullable=False, default=0)
    illuminate_kills = Column(BigInteger, nullable=False, default=0)
    friendly_kills = Column(BigInteger, nullable=False, default=0)
    grenade_kills = Column(BigInteger, nullable=False, default=0)
    melee_kills = Column(BigInteger, nullable=False, default=0)
    eagle_kills = Column(BigInteger, nullable=False, default=0)
    deaths = Column(BigInteger, nullable=False, default=0)
    shots_fired = Column(BigInteger, nullable=False, default=0)
    shots_hit = Column(BigInteger, nullable=False, default=0)
    orbitals_used = Column(BigInteger, nullable=False, default=0)
    defensive_strats = Column(BigInteger, nullable=False, default=0)
    eagle_strats = Column(BigInteger, nullable=False, default=0)
    supply_strats = Column(BigInteger, nullable=False, default=0)
    objectives_done = Column(BigInteger, nullable=False, default=0)
    missions_played = Column(BigInteger, nullable=False, default=0)
    missions_won = Column(BigInteger, nullable=False, default=0)
    time_played = Column(BigInteger, nullable=False, default=0)
    samples = Column(BigInteger, nullable=False, default=0)
    total_xp = Column(BigInteger, nullable=False, default=0)
