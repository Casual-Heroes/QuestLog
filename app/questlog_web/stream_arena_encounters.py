"""Canonical visual-to-authoritative encounter roster for Stream Arena."""

from __future__ import annotations

# Visual identity fields are shared with Meld. Combat values are added below by
# QuestLog and are never accepted from the renderer.
ENCOUNTER_MANIFEST = (
    # Existing roster
    ("er_soldier", "REDMANE SOLDIER PATROL", "Elden Ring", False, "MINION PATROL", "Greatsword Overhead Slash"),
    ("lop_butler", "KRAT AUTOMATON BUTLER", "Lies of P", False, "PUPPET FRENZY", "Steam Whistle Cleave"),
    ("surge_scrapper", "CREO RIG SCRAPPER", "The Surge", False, "ROGUE EXOSUIT", "Overcharged Piston Slam"),
    ("er_cleanrot", "CLEANROT KNIGHT", "Elden Ring", False, "ELITE KNIGHT", "Golden Halo Ring"),
    ("thymesia_corvus", "CORVUS PLAGUE ECHO", "Thymesia", False, "PLAGUE ELITE", "Plague Claw Ravage"),
    ("ms_hadern", "HADERN THE DELIVERER", "Mortal Shell", False, "HARDENED SHELL", "Stone Harden Counter"),
    ("lop_fuoco", "KING'S FLAME FUOCO", "Lies of P", True, "MINI-BOSS", "Molten Core Eruption"),
    ("cv_queens_knight", "QUEEN'S KNIGHT", "Code Vein", True, "DEMIGOD BOSS", "Ichor Teleport Thrust"),
    ("surge_cerberus", "BLACK CERBERUS EXOSUIT", "The Surge", True, "DEMIGOD BOSS", "PAX Missile Barrage"),
    ("er_radahn", "STARSCOURGE RADAHN", "Elden Ring", True, "FESTIVAL RAID BOSS", "Gravitational Collapsing Impact"),

    # Remnant: From the Ashes
    ("rem1_root_hollow", "ROOT HOLLOW", "Remnant: From the Ashes", False, "ROOT SWARM", "Rolling Splinter Bomb"),
    ("rem1_slayer", "ROOT SLAYER", "Remnant: From the Ashes", False, "ELITE ROOT", "Incendiary Bolt Volley"),
    ("rem1_pan_swordsman", "PAN SPEAR REFLECTOR", "Remnant: From the Ashes", False, "JUNGLE WARRIOR", "Spinning Spear Flurry"),
    ("rem1_swamp_corpse", "ISKAL SWARM INSECT", "Remnant: From the Ashes", False, "INFESTED", "Acid Hive Spores"),
    ("rem1_wasteland_scavenger", "RHOHM WASTELAND BEGGAR", "Remnant: From the Ashes", False, "RADIATION SCAVENGER", "Radioactive Staff Burst"),
    ("rem1_anointed_golem", "VHYR BURIED SENTINEL", "Remnant: From the Ashes", False, "ANCIENT CONSTRUCT", "Sun Beam Beam Cannon"),
    ("rem1_root_brute", "ROOT JUGGERNAUT", "Remnant: From the Ashes", False, "ROOT BRUTE", "Earthquake Club Smash"),
    ("rem1_iskal_infected", "ISKAL CENTIPEDE STALKER", "Remnant: From the Ashes", False, "VENOM STALKER", "Poison Spike Spits"),
    ("rem1_shroud", "SHROUD", "Remnant: From the Ashes", True, "DUNGEON BOSS", "Mortar Artillery Rain"),
    ("rem1_singe", "SINGE THE ASH DRAGON", "Remnant: From the Ashes", True, "WORLD BOSS", "Napalm Firebreath Sweep"),
    ("rem1_ent", "THE ENT", "Remnant: From the Ashes", True, "WORLD BOSS", "Shockwave Stomp & Spore Mortar"),

    # Remnant II
    ("rem2_dran_grenadier", "DRAN TOWN ANARCHIST", "Remnant II", False, "DRAN MOB", "Molotov Pitch"),
    ("rem2_fae_soldier", "ROYAL FAE ARCHER", "Remnant II", False, "FAE PALACE GUARD", "Needle Arrow Snipe"),
    ("rem2_nerud_drone", "N'ERUD SENTINEL ORB", "Remnant II", False, "TECH CONSTRUCT", "Graviton Particle Beam"),
    ("rem2_root_tumbler", "ROOT BULWARK ROLLER", "Remnant II", False, "ROOT SIEGE", "Bramble Steamroll"),
    ("rem2_spectral_stalker", "N'ERUD SPECTRAL DRIFTER", "Remnant II", False, "ASTRAL PHANTOM", "Phase Warp Strike"),
    ("rem2_fae_heavy", "FAE DUAL-SWORD INQUISITOR", "Remnant II", False, "ELITE KNIGHT", "Crossed Scythe Dash"),
    ("rem2_root_sniper", "ROOT HEART PIERCER", "Remnant II", False, "AMBUSH SNIPER", "Needle Wood Volley"),
    ("rem2_lab_golem", "LABYRINTH SEGMENT SENTRY", "Remnant II", False, "DIMENSIONAL SENTINEL", "Geometric Laser Grid"),
    ("rem2_nightweaver", "THE NIGHTWEAVER", "Remnant II", True, "REALM DEMIGOD", "Spiders From the Ceiling & Heart Grab"),
    ("rem2_sha_hala", "SHA'HALA: SPECTRAL GUARDIAN", "Remnant II", True, "VOID TITAN", "Singularity Black Hole Collapse"),
    ("rem2_annihilation", "ANNIHILATION", "Remnant II", True, "APOCALYPSE BOSS", "Reality Glitch Sword Slam"),

    # Mortal Shell II
    ("ms2_brigand_cleaver", "FALLGRIM BRIGAND", "Mortal Shell II", False, "AMBUSH SCAVENGER", "Rusty Cleaver Chop"),
    ("ms2_nocteserper", "NOCTESERPER CRAWLER", "Mortal Shell II", False, "TAR BEAST", "Pouncing Jaw Snap"),
    ("ms2_flame_acolyte", "ENRAGED ACOLYTE OF ASH", "Mortal Shell II", False, "PYRE ZEALOT", "Molten Brand Thrust"),
    ("ms2_obsidian_knight", "OBSIDIAN BASALT REAVER", "Mortal Shell II", False, "ELITE SHELL", "Martyr's Greatsword Slash"),
    ("ms2_crypt_ghoul", "CRYPT TAR STALKER", "Mortal Shell II", False, "UNDEAD GHOUL", "Rabid Claw Frenzy"),
    ("ms2_herald_fanatic", "REVERED SYBIL HERALD", "Mortal Shell II", False, "CULTIST HERALD", "Nectar Wave Blast"),
    ("ms2_tar_gargoyle", "FALLGRIM TAR WING", "Mortal Shell II", False, "AERIAL PREDATOR", "Screeching Swoop Talon"),
    ("ms2_iron_brute", "TEMPLE MACE WARDEN", "Mortal Shell II", False, "HEAVY WARDEN", "Cudgel Crushing Smash"),
    ("ms2_imrod", "IMROD THE UNREPENTANT", "Mortal Shell II", True, "TEMPLE BOSS", "Roaring Censer Smite"),
    ("ms2_tarsus", "TARSUS THE FIRST MARTYR", "Mortal Shell II", True, "TEMPLE BOSS", "Blizzard Spin & Ice Spikes"),
    ("ms2_unchained", "THE UNCHAINED TITAN", "Mortal Shell II", True, "APEX GOD", "Tar Tsunami Tidal Wave"),

    # NieR: Automata
    ("nier_stubby", "SMALL STUBBY MACHINE", "NieR: Automata", False, "MACHINE LIFEFORM", "Pogo Jump Headbutt"),
    ("nier_biped", "MEDIUM BIPED AXEMAN", "NieR: Automata", False, "COMBAT MACHINE", "Hatchet Swing Combo"),
    ("nier_flyer", "FLYER MACHINE WING", "NieR: Automata", False, "AERIAL MACHINE", "Homing Red Energy Orbs"),
    ("nier_multi_leg", "MULTI-LEG MEDIUM WALKER", "NieR: Automata", False, "HEAVY STALKER", "Spinning Drill Kick"),
    ("nier_goliath_biped", "GOLIATH BIPED CRUSHER", "NieR: Automata", False, "GOLIATH CLASS", "Heavy Stomp & Plasma Ring"),
    ("nier_clown_machine", "FESTIVAL CLOWN MACHINE", "NieR: Automata", False, "FESTIVAL CORRUPT", "Confetti Cannon Burst"),
    ("nier_shield_machine", "ENERGY SHIELD MACHINE", "NieR: Automata", False, "DEFENDER CONSTRUCT", "Magnetic Shield Counter"),
    ("nier_worm_machine", "SEGMENTED COIL DRILL", "NieR: Automata", False, "BURROWING MACHINE", "Sand Eruption Ambush"),
    ("nier_beauvoir", "BEAUVOIR (OPERA SINGER)", "NieR: Automata", True, "OPERA DIVA BOSS", "Laser Chorus & Android Puppet Rakes"),
    ("nier_engels", "ENGELS (GOLIATH CLASS)", "NieR: Automata", True, "COLOSSAL BOSS", "Giant Buzzsaw Arm Sweep"),
    ("nier_ko_shi", "KO-SHI & RO-SHI", "NieR: Automata", True, "SPIRE DUO BOSS", "Twin Fusion Laser Spire"),

    # The First Berserker: Khazan
    ("khazan_pell_los_soldier", "PELL LOS EMPIRE GUARDSMAN", "The First Berserker: Khazan", False, "IMPERIAL GUARD", "Phalanx Shield Bash"),
    ("khazan_nether_wraith", "NETHERWORLD BLADE WRAITH", "The First Berserker: Khazan", False, "SHADOW WRAITH", "Spectral Twin Slash"),
    ("khazan_mountain_yeti", "HEINMACH FROST MAW", "The First Berserker: Khazan", False, "BEAST HUNTER", "Glacial Pounce Roar"),
    ("khazan_berserk_renegade", "OUTCAST AXE BERSERKER", "The First Berserker: Khazan", False, "BERSERK MARAUDER", "Whirlwind Dual Cleave"),
    ("khazan_flame_zealot", "DRAGON CULT PYROMANCER", "The First Berserker: Khazan", False, "FIRE ZEALOT", "Dragon Breath Eruption"),
    ("khazan_blade_master", "IMPERIAL SHADOW DUELIST", "The First Berserker: Khazan", False, "ELITE ASSASSIN", "Flash Step Decapitation"),
    ("khazan_corrupted_monk", "TOMB WARDEN OF OZMA", "The First Berserker: Khazan", False, "CORRUPTED WARDEN", "Blighted Chain Lash"),
    ("khazan_iron_sentinel", "EMPIRE TOWER BARRICADER", "The First Berserker: Khazan", False, "HEAVY PHALANX", "Earthsplitter Shield Slam"),
    ("khazan_viper", "VIPER (BLADE REAPER)", "The First Berserker: Khazan", True, "GAUNTLET BOSS", "Blood Frenzy Flurry & Cross Cut"),
    ("khazan_volbaino", "VOLBAINO THE FLAME GOLIATH", "The First Berserker: Khazan", True, "FORGE OVERLORD", "Anvil Cleave & Molten Shockwave"),
    ("khazan_ozma", "OZMA OF CHAOS", "The First Berserker: Khazan", True, "APEX CHAOS GOD", "Netherworld Cataclysm Portal"),

    # Expanded originals
    ("er_omen_killer", "OMENKILLER OF VOLCANO MANOR", "Elden Ring", False, "ELITE EXECUTIONER", "Serrated Cleaver Slam"),
    ("lop_mad_donkey", "MAD DONKEY STALKER", "Lies of P", False, "STALKER OUTCAST", "Bone-Cutting Greatsword Slam"),
    ("cv_cerberus_soldier", "SILVA CERBERUS TROOPER", "Code Vein", False, "LOST TROOPER", "Bayonet Ichor Burst"),
    ("thymesia_vampire", "ROYAL GARDEN HALBERDIER", "Thymesia", False, "MUTATED NOBLE", "Halberd Sweeping Gale"),
    ("er_malenia", "MALENIA, BLADE OF MIQUELLA", "Elden Ring", True, "DEMIGOD MYTHIC", "Waterfowl Dance & Scarlet Aeonia"),
)


AUTHORITATIVE_COMBAT = {
    # max_hp, duration_seconds, encounter_reward_pool, chat_damage_multiplier
    "er_soldier": (25, 90, 45, 1.00),
    "lop_butler": (35, 90, 65, 1.00),
    "surge_scrapper": (50, 100, 95, 1.10),
    "er_cleanrot": (70, 120, 135, 1.20),
    "thymesia_corvus": (75, 120, 145, 1.20),
    "ms_hadern": (80, 120, 150, 1.20),
    "lop_fuoco": (100, 140, 190, 1.35),
    "cv_queens_knight": (140, 160, 260, 1.50),
    "surge_cerberus": (150, 160, 280, 1.50),
    "er_radahn": (180, 180, 350, 1.75),
    "rem1_root_hollow": (28, 90, 50, 1.00),
    "rem1_slayer": (62, 110, 120, 1.15),
    "rem1_pan_swordsman": (48, 100, 90, 1.05),
    "rem1_swamp_corpse": (32, 90, 60, 1.00),
    "rem1_wasteland_scavenger": (42, 95, 80, 1.05),
    "rem1_anointed_golem": (58, 105, 110, 1.10),
    "rem1_root_brute": (72, 115, 135, 1.20),
    "rem1_iskal_infected": (54, 100, 100, 1.10),
    "rem1_shroud": (110, 140, 210, 1.35),
    "rem1_singe": (155, 165, 290, 1.50),
    "rem1_ent": (165, 170, 310, 1.50),
    "rem2_dran_grenadier": (34, 90, 65, 1.00),
    "rem2_fae_soldier": (44, 95, 85, 1.05),
    "rem2_nerud_drone": (40, 95, 75, 1.05),
    "rem2_root_tumbler": (56, 105, 105, 1.10),
    "rem2_spectral_stalker": (52, 100, 95, 1.10),
    "rem2_fae_heavy": (74, 115, 140, 1.20),
    "rem2_root_sniper": (46, 95, 85, 1.05),
    "rem2_lab_golem": (65, 110, 125, 1.15),
    "rem2_nightweaver": (160, 165, 300, 1.50),
    "rem2_sha_hala": (190, 180, 375, 1.75),
    "rem2_annihilation": (210, 190, 420, 1.75),
    "ms2_brigand_cleaver": (30, 90, 55, 1.00),
    "ms2_nocteserper": (38, 90, 70, 1.00),
    "ms2_flame_acolyte": (48, 100, 90, 1.05),
    "ms2_obsidian_knight": (78, 120, 145, 1.20),
    "ms2_crypt_ghoul": (36, 90, 65, 1.00),
    "ms2_herald_fanatic": (50, 100, 95, 1.05),
    "ms2_tar_gargoyle": (42, 95, 80, 1.05),
    "ms2_iron_brute": (68, 110, 130, 1.15),
    "ms2_imrod": (135, 150, 250, 1.45),
    "ms2_tarsus": (145, 155, 270, 1.45),
    "ms2_unchained": (200, 185, 400, 1.75),
    "nier_stubby": (26, 90, 50, 1.00),
    "nier_biped": (45, 95, 85, 1.05),
    "nier_flyer": (36, 90, 70, 1.00),
    "nier_multi_leg": (58, 105, 110, 1.10),
    "nier_goliath_biped": (76, 120, 145, 1.20),
    "nier_clown_machine": (38, 90, 75, 1.00),
    "nier_shield_machine": (52, 100, 100, 1.10),
    "nier_worm_machine": (64, 110, 120, 1.15),
    "nier_beauvoir": (150, 160, 280, 1.50),
    "nier_engels": (185, 180, 360, 1.75),
    "nier_ko_shi": (175, 175, 340, 1.65),
    "khazan_pell_los_soldier": (35, 90, 65, 1.00),
    "khazan_nether_wraith": (46, 95, 90, 1.05),
    "khazan_mountain_yeti": (60, 105, 115, 1.10),
    "khazan_berserk_renegade": (50, 100, 95, 1.05),
    "khazan_flame_zealot": (44, 95, 85, 1.05),
    "khazan_blade_master": (70, 115, 135, 1.20),
    "khazan_corrupted_monk": (55, 105, 105, 1.10),
    "khazan_iron_sentinel": (75, 120, 140, 1.20),
    "khazan_viper": (145, 155, 270, 1.45),
    "khazan_volbaino": (160, 165, 300, 1.50),
    "khazan_ozma": (215, 195, 440, 1.75),
    "er_omen_killer": (66, 110, 125, 1.15),
    "lop_mad_donkey": (42, 95, 80, 1.05),
    "cv_cerberus_soldier": (48, 100, 90, 1.05),
    "thymesia_vampire": (54, 100, 100, 1.10),
    "er_malenia": (220, 200, 450, 1.80),
}


def _build_catalog():
    catalog = {}
    manifest_keys = {row[0] for row in ENCOUNTER_MANIFEST}
    if manifest_keys != set(AUTHORITATIVE_COMBAT):
        raise RuntimeError("Visual and combat encounter manifests must have identical keys")
    for encounter_key, name, game, is_boss, tier, attack in ENCOUNTER_MANIFEST:
        if encounter_key in catalog:
            raise RuntimeError(f"Duplicate Stream Arena encounter key: {encounter_key}")
        max_hp, duration_seconds, reward_pool, damage_multiplier = AUTHORITATIVE_COMBAT[encounter_key]
        if not (1 <= max_hp <= 10_000 and 30 <= duration_seconds <= 3_600):
            raise RuntimeError(f"Unsafe Stream Arena combat bounds for {encounter_key}")
        if not (0 <= reward_pool <= 1_000 and 0.5 <= damage_multiplier <= 3.0):
            raise RuntimeError(f"Unsafe Stream Arena reward/damage bounds for {encounter_key}")
        catalog[encounter_key] = {
            "game": game,
            "name": name,
            "subtitle": tier.title(),
            "tier": tier,
            "is_boss": is_boss,
            "max_hp": max_hp,
            "duration_seconds": duration_seconds,
            "hero_point_pool": reward_pool,
            "chat_damage_multiplier": damage_multiplier,
            "attack_telegraph": attack,
        }
    enemy_count = sum(1 for item in catalog.values() if not item["is_boss"])
    boss_count = sum(1 for item in catalog.values() if item["is_boss"])
    game_count = len({item["game"] for item in catalog.values()})
    if (len(catalog), enemy_count, boss_count, game_count) != (70, 50, 20, 11):
        raise RuntimeError(
            "Stream Arena manifest must contain exactly 70 encounters, "
            "50 enemies, 20 bosses, and 11 games"
        )
    return catalog


ENCOUNTER_CATALOG = _build_catalog()
ENCOUNTER_GAMES = tuple(sorted({item["game"] for item in ENCOUNTER_CATALOG.values()}))
