"""Player-facing routes cross-checked against ERR 2.3.9.1 dialogue and regulation."""

ALTAR = "Altar of Anticipation, Chapel of Anticipation"
ENIA = "Finger Reader Enia, Roundtable Hold"
GRACE = "Site of Grace"
DRAGON_CATHEDRAL = "Cathedral of Dragon Communion, Caelid"
DRAGON_ALTAR = "Grand Altar of Dragon Communion, Realm of Shadow"

# These entries were reported as purchases solely because they occupy shop
# parameters. No current dialogue binding was verified for these ranges.
def unresolved_inventory(shop_id):
    return (
        shop_id in {100025, 100026}
        or 600000 <= shop_id <= 600099
        or 900000 <= shop_id <= 900039
        or 102400 <= shop_id <= 102403
        or 1600100 <= shop_id <= 1600499
    )


def shop_route(shop_id):
    """Return the menu or vendor and the prerequisites for the exact stock."""
    if shop_id == 50001227:
        return ALTAR, "Exchange 10 Starlight Tokens at the Altar of Anticipation."
    if 102100 <= shop_id <= 102199:
        return ENIA, "Choose Power of Remembrance and exchange the required Remembrance."
    if 101950 <= shop_id <= 101999:
        return DRAGON_CATHEDRAL, "Offer Dragon Hearts. Some incantations require defeating their associated dragon first."
    if 102350 <= shop_id <= 102351:
        return DRAGON_ALTAR, "Defeat Bayle the Dread, then exchange the Heart of Bayle."
    if shop_id == 102355:
        return DRAGON_ALTAR, "Offer Dragon Hearts at the Grand Altar."
    if 100475 <= shop_id <= 100479:
        return "Snowfield Troll near Castle Sol", "Speak to the troll near the Church of the Eclipse Site of Grace."
    if 108000 <= shop_id <= 108999:
        return "Merchant Kalé, Church of Elleh", "Check Kalé’s Supply Pledge stock after pledging with the relevant nomadic merchant."
    if 700000 <= shop_id <= 700039:
        return "Merchant Kalé, Church of Elleh", "Trade the required ingredient through Kalé’s alchemy inventory."
    if 514600 <= shop_id <= 514699:
        return "Nomadic Merchant near Castle Morne Rampart", "Check the merchant’s bounty stock in the Weeping Peninsula after the bounty unlocks."
    if 800000 <= shop_id <= 889999:
        return "Runeforging at a Site of Grace", "Rest at a Site of Grace, select Strengthen Character → Runeforging, and spend the required Rune Pieces after obtaining the associated Great Rune."
    if 899000 <= shop_id <= 899002:
        return "Runeforging materials at a Site of Grace", "Check the materials stock in the Runeforging menu."
    if 1301000 <= shop_id <= 1309999:
        return "Shadowed Curios at a Site of Grace", "Find the matching sealed Curio, then choose Strengthen Character → Shadowed Curios. Spend Ember Pieces to unseal or strengthen it."
    if any(start <= shop_id <= start + 999 for start in (2000000, 2001000, 2002000, 2003000)):
        return "Multiplayer rewards, Roundtable Hold", "Exchange the required multiplayer coins at the Roundtable Hold reward shop."
    if 3000000 <= shop_id <= 3299999:
        return "Artifact selection or enhancement", "This entry belongs to the Artifact system. Artifacts are disabled in normal play in Reforged 2.3.9.1."
    return None


# Lot identities are from the exact regulation. The release notes name the
# new enemy families. Existing in-game text names the inherited NPCs.
ENEMY_LOT_ACTORS = {
    438444000: "Large Glintstone Digger",
    484000000: "Putrescent Bonemass",
    485000010: "Putrescent enemy in the Stone Coffin Fissure",
    486000000: "Roundtable Ambassador",
    486000100: "Roundtable Ambassador",
    486001000: "Roundtable Ambassador",
    486000001: "Roundtable Ambassador",
    486000101: "Roundtable Ambassador",
    486000102: "Roundtable Ambassador",
    486000103: "Roundtable Ambassador",
}
NPC_REWARDS = {
    111500: ("Blaidd the Half-Wolf", "Finish Ranni’s quest, then defeat Blaidd outside Ranni’s Rise."),
    116000: ("Redmane Freyja", "Follow Redmane Freyja’s quest and collect her sword when she dies. The Three-Path Cross pin marks an earlier meeting, not the final reward."),
}


# Exact exchange costs from ShopLineupParam and EquipMtrlSetParam.
EXCHANGE_COST = {
    102100: (10000, 1, 'Remembrance of the Grafted'),
    102101: (10000, 1, 'Remembrance of the Grafted'),
    102102: (10000, 1, 'Remembrance of the Starscourge'),
    102103: (10000, 1, 'Remembrance of the Starscourge'),
    102104: (10000, 1, 'Remembrance of the Omen King'),
    102105: (10000, 1, 'Remembrance of the Omen King'),
    102106: (10000, 1, 'Remembrance of the Blasphemous'),
    102107: (10000, 1, 'Remembrance of the Blasphemous'),
    102108: (10000, 1, 'Remembrance of the Rot Goddess'),
    102109: (10000, 1, 'Remembrance of the Rot Goddess'),
    102110: (10000, 1, 'Remembrance of the Blood Lord'),
    102111: (10000, 1, 'Remembrance of the Blood Lord'),
    102112: (10000, 1, 'Remembrance of the Black Blade'),
    102113: (10000, 1, 'Remembrance of the Black Blade'),
    102114: (10000, 1, 'Remembrance of the Warrior'),
    102115: (10000, 1, 'Remembrance of the Warrior'),
    102116: (10000, 1, 'Remembrance of the Dragonlord'),
    102117: (10000, 1, 'Remembrance of the Dragonlord'),
    102118: (10000, 1, 'Remembrance of the Full Moon Queen'),
    102119: (10000, 1, 'Remembrance of the Full Moon Queen'),
    102120: (10000, 1, 'Remembrance of the Lichdragon'),
    102121: (10000, 1, 'Remembrance of the Lichdragon'),
    102122: (10000, 1, 'Remembrance of the Fire Giant'),
    102123: (10000, 1, 'Remembrance of the Fire Giant'),
    102124: (10000, 1, 'Remembrance of the Regal Ancestor'),
    102125: (10000, 1, 'Remembrance of the Regal Ancestor'),
    102126: (10000, 1, 'Elden Remembrance'),
    102127: (10000, 1, 'Elden Remembrance'),
    102128: (10000, 1, 'Remembrance of the Naturalborn'),
    102129: (10000, 1, 'Remembrance of the Naturalborn'),
    102130: (10000, 1, 'Remembrance of the Grafted'),
    102131: (10000, 1, 'Remembrance of the Starscourge'),
    102132: (10000, 1, 'Remembrance of the Omen King'),
    102133: (10000, 1, 'Remembrance of the Blasphemous'),
    102134: (10000, 1, 'Remembrance of the Rot Goddess'),
    102135: (10000, 1, 'Remembrance of the Blood Lord'),
    102136: (10000, 1, 'Remembrance of the Black Blade'),
    102137: (10000, 1, 'Remembrance of the Warrior'),
    102138: (10000, 1, 'Remembrance of the Dragonlord'),
    102139: (10000, 1, 'Remembrance of the Full Moon Queen'),
    102140: (10000, 1, 'Remembrance of the Lichdragon'),
    102141: (10000, 1, 'Remembrance of the Fire Giant'),
    102142: (10000, 1, 'Remembrance of the Regal Ancestor'),
    102143: (10000, 1, 'Elden Remembrance'),
    102144: (10000, 1, 'Remembrance of the Naturalborn'),
    102145: (10000, 1, 'Remembrance of the Dragonlord'),
    102146: (10000, 1, 'Remembrance of the Full Moon Queen'),
    102147: (10000, 1, 'Elden Remembrance'),
    102148: (10000, 1, 'Remembrance of the Naturalborn'),
    102149: (10000, 1, 'Remembrance of the Blood Lord'),
    102150: (10000, 1, 'Remembrance of the Dancing Lion'),
    102151: (10000, 1, 'Remembrance of the Dancing Lion'),
    102152: (10000, 1, 'Remembrance of the Twin Moon Knight'),
    102153: (10000, 1, 'Remembrance of the Twin Moon Knight'),
    102154: (10000, 1, 'Remembrance of the Wild Boar Rider'),
    102155: (10000, 1, 'Remembrance of the Wild Boar Rider'),
    102156: (10000, 1, 'Remembrance of Putrescence'),
    102157: (10000, 1, 'Remembrance of Putrescence'),
    102158: (10000, 1, 'Remembrance of the Saint of the Bud'),
    102159: (10000, 1, 'Remembrance of the Saint of the Bud'),
    102160: (10000, 1, 'Remembrance of the Elder Inquisitor'),
    102161: (10000, 1, 'Remembrance of the Elder Inquisitor'),
    102162: (10000, 1, 'Remembrance of the Lord of Frenzied Flame'),
    102163: (10000, 1, 'Remembrance of the Lord of Frenzied Flame'),
    102164: (10000, 1, 'Remembrance of the Shadow Sunflower'),
    102165: (10000, 1, 'Remembrance of the Shadow Sunflower'),
    102166: (10000, 1, 'Remembrance of the Impaler'),
    102167: (10000, 1, 'Remembrance of the Impaler'),
    102168: (10000, 1, 'Remembrance of the Mother of Fingers'),
    102169: (10000, 1, 'Remembrance of the Mother of Fingers'),
    102170: (10000, 1, 'Remembrance of a God and a Lord'),
    102171: (10000, 1, 'Remembrance of a God and a Lord'),
    102172: (10000, 1, 'Remembrance of a God and a Lord'),
    102173: (10000, 1, 'Remembrance of the Dancing Lion'),
    102174: (10000, 1, 'Remembrance of the Twin Moon Knight'),
    102175: (10000, 1, 'Remembrance of the Wild Boar Rider'),
    102176: (10000, 1, 'Remembrance of Putrescence'),
    102177: (10000, 1, 'Remembrance of the Saint of the Bud'),
    102178: (10000, 1, 'Remembrance of the Elder Inquisitor'),
    102179: (10000, 1, 'Remembrance of the Lord of Frenzied Flame'),
    102180: (10000, 1, 'Remembrance of the Shadow Sunflower'),
    102181: (10000, 1, 'Remembrance of the Impaler'),
    102182: (10000, 1, 'Remembrance of the Mother of Fingers'),
    102183: (10000, 1, 'Remembrance of a God and a Lord'),
    102184: (10000, 1, 'Remembrance of the Sovereign Eternal'),
    102185: (10000, 1, 'Remembrance of the Sovereign Eternal'),
    102186: (10000, 1, 'Remembrance of the Sovereign Eternal'),
    2000001: (10, 10, "Cooperator's Coin"),
    2000002: (3, 3, "Cooperator's Coin"),
    2000003: (1, 1, "Cooperator's Coin"),
    2000004: (1, 1, "Cooperator's Coin"),
    2000005: (3, 3, "Cooperator's Coin"),
    2000011: (50, 50, "Cooperator's Coin"),
    2000012: (50, 50, "Cooperator's Coin"),
    2001001: (10, 10, "Invader's Coin"),
    2001002: (3, 3, "Invader's Coin"),
    2001003: (1, 1, "Invader's Coin"),
    2001004: (1, 1, "Invader's Coin"),
    2001005: (3, 3, "Invader's Coin"),
    2001011: (50, 50, "Invader's Coin"),
    2001012: (50, 50, "Invader's Coin"),
    2002001: (10, 10, "Redeemer's Coin"),
    2002002: (3, 3, "Redeemer's Coin"),
    2002003: (1, 1, "Redeemer's Coin"),
    2002004: (1, 1, "Redeemer's Coin"),
    2002005: (3, 3, "Redeemer's Coin"),
    2002011: (50, 50, "Redeemer's Coin"),
    2002012: (50, 50, "Redeemer's Coin"),
    2003000: (10, 10, "Hero's Coin"),
    2003002: (3, 3, "Hero's Coin"),
    2003003: (1, 1, "Hero's Coin"),
    2003004: (1, 1, "Hero's Coin"),
    2003005: (3, 3, "Hero's Coin"),
    2003011: (50, 50, "Hero's Coin"),
    2003012: (50, 50, "Hero's Coin"),
}


# Current reward-lot roots, matched to the exact wiki encounter.
REMEMBRANCE_REWARDS = {
    2950: ('Godrick the Grafted', 'Stormveil Castle', 'Godrick the Grafted (Stormveil Castle)'),
    2951: ('Starscourge Radahn', 'Wailing Dunes', 'Starscourge Radahn (Wailing Dunes)'),
    2952: ('Morgott, the Omen King', 'Leyndell, Royal Capital', 'Morgott, the Omen King (Leyndell, Royal Capital)'),
    2953: ('God-Devouring Serpent / Rykard', 'Volcano Manor', 'God-Devouring Serpent / Rykard (Volcano Manor)'),
    2954: ('Malenia, Blade of Miquella', 'Elphael, Brace of the Haligtree', 'Malenia, Blade of Miquella (Elphael, Brace of the Haligtree)'),
    2955: ('Mohg, Lord of Blood', 'Mohgwyn Palace', 'Mohg, Lord of Blood (Mohgwyn Palace)'),
    2956: ('Maliketh, the Black Blade', 'Crumbling Farum Azula', 'Maliketh, the Black Blade (Crumbling Farum Azula)'),
    2957: ('Hoarah Loux / Godfrey', 'Leyndell, Ashen Capital', 'Hoarah Loux / Godfrey (Leyndell, Ashen Capital)'),
    2958: ('Dragonlord Placidusax', 'Crumbling Farum Azula', 'Dragonlord Placidusax (Crumbling Farum Azula)'),
    2959: ('Rennala, Queen of the Full Moon', 'Raya Lucaria Academy', 'Rennala, Queen of the Full Moon (Raya Lucaria Academy)'),
    2960: ('Lichdragon Fortissax', 'Deeproot Depths', 'Lichdragon Fortissax (Deeproot Depths)'),
    2961: ('Fire Giant', 'Mountaintops of the Giants', 'Fire Giant (Mountaintops of the Giants)'),
    2962: ('Regal Ancestor Spirit', 'Nokron, Eternal City', 'Regal Ancestor Spirit (Nokron, Eternal City)'),
    2963: ('Elden Beast', 'Elden Throne', 'Elden Beast (Elden Throne)'),
    2964: ('Astel, Naturalborn of the Void', 'Grand Cloister', 'Astel, Naturalborn of the Void (Grand Cloister)'),
    2965: ('Asimi, the Sovereign Eternal', 'Eternal City of the Black Cradle', 'Asimi, the Sovereign Eternal (Eternal City of the Black Cradle)'),
    2002900: ('Commander Gaius', 'Scaduview', 'Commander Gaius (Scaduview)'),
    2002901: ('Messmer the Impaler', 'Shadow Keep', 'Messmer the Impaler (Scadu Altus)'),
    2002902: ('Scadutree Avatar', 'Scadutree Base', 'Scadutree Avatar (Scaduview)'),
    2002903: ('Rellana, Twin Moon Knight', 'Castle Ensis', 'Rellana, Twin Moon Knight (Gravesite Plain)'),
    2002904: ('Romina, Saint of the Bud', 'Church of the Bud', 'Romina, Saint of the Bud (Ancient Ruins of Rauh)'),
    2002905: ('Divine Beast Dancing Lion', 'Belurat, Tower Settlement', 'Divine Beast Dancing Lion (Gravesite Plain)'),
    2002906: ('Jori, Elder Inquisitor', 'Darklight Catacombs', 'Jori, Elder Inquisitor (Scadu Altus)'),
    2002907: ('Promised Consort Radahn', 'Enir-Ilim', 'Promised Consort Radahn (Enir-Ilim)'),
    2002908: ('Midra, Lord of Frenzied Flame', 'Midra’s Manse', 'Midra, Lord of Frenzied Flame (Abyssal Woods)'),
    2002909: ('Metyr, Mother of Fingers', 'Finger Ruins of Miyr', 'Metyr, Mother of Fingers (Ancient Ruins of Rauh)'),
    2002910: ('Putrescent Knight', 'Stone Coffin Fissure', 'Putrescent Knight (Cerulean Coast)'),
}


# Deterministic placements with 1,000 points in their current item lot.
MATERIAL_PICKUPS = {
    2020006: (2046440070, "Black Pyrefly", "Gravesite Plain", "Greatbridge, North",
              4766.695, 5285.359, False, "err:treasure:3610", 2),
    2020035: (2049460550, "Furnace Visage", "Shadow Keep", "Castle Watering Hole",
              5615.679, 4693.052, True, "err:treasure:3997", 1),
}


def material_pickup_marker(ident):
    lot, name, area, grace, x, y, chest, marker_id, quantity = MATERIAL_PICKUPS[ident]
    action = "Open the marked chest" if chest else "Collect the marked pickup"
    return {
        "id": marker_id, "chest": chest,
        "kind": "item", "label": name, "layer": "shadow_realm",
        "x": x, "y": y, "lot_id": lot, "source": "reference",
        "acquisition_source_type": "map_pickup", "acquisition_label": area,
        "description": f"{action} in {area}, near the {grace} Site of Grace.",
        "loot": [{"id": f"err:goods:{ident}", "category": "item",
                  "name": name, "quantity": quantity}],
    }
