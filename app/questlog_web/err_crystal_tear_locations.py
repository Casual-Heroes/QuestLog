"""ERR 2.3.9.1 tear rewards joined through ItemLotParam_map and the map/event files."""

# Grouped awards start at the lot passed to the event. The following rows
# hold the individual tears and have separate one-time acquisition flags.
# Each point is the basin or reward actor in the indicated MSB, projected
# into the atlas. Several rewards can share one source.
_SOURCES = (
    ("m60_41_53_00", 1041530800, 30320, "Minor Erdtree, Altus Plateau",
     "Defeat Wormface at the Minor Erdtree near Woodfolk Ruins.", 3378.460, 2914.846,
     ((11000, 30321, "Crimsonspill Crystal Tear"),)),
    ("m60_45_37_00", "AEG099_075_9000", 1045370300, "Minor Erdtree, Mistwood",
     "Collect the tear from the basin at the foot of the Minor Erdtree in Mistwood.", 4545.721, 7094.009,
     ((11001, 1045370301, "Viridianspill Crystal Tear"),)),
    ("m60_52_56_00", 1052560800, 30525, "Minor Erdtree, Mountaintops of the Giants",
     "Defeat the Erdtree Avatar at the Minor Erdtree near Whiteridge Road.", 6227.978, 2106.264,
     ((11007, 30526, "Crimson Bubbletear"),)),
    ("m60_43_33_00", 1043330800, 30185, "Minor Erdtree, Weeping Peninsula",
     "Defeat the Erdtree Avatar at the Minor Erdtree near Tombsward Catacombs.", 3912.247, 8045.099,
     ((11008, 30186, "Opaline Bubbletear"),)),
    ("m60_47_40_00", 1047400800, 30410, "Minor Erdtree, western Caelid",
     "Defeat the Putrid Avatar at the Minor Erdtree by the Minor Erdtree Catacombs.", 4889.667, 6169.452,
     ((11010, 30410, "Viridianburst Crystal Tear"), (11028, 30411, "Flame-Shrouding Cracked Tear"))),
    ("m60_33_43_00", 1033430800, 30205, "Minor Erdtree, southwestern Liurnia",
     "Defeat the Erdtree Avatar at the Minor Erdtree near Road’s End Catacombs.", 1450.488, 5472.867,
     ((11016, 30206, "Ruptured Crystal Tear"),)),
    ("m60_37_54_00", 1037540810, 30380, "Minor Erdtree, Mt. Gelmir",
     "Defeat the Ulcerated Tree Spirit at the Minor Erdtree near Seethewater Cave.", 2398.569, 2761.076,
     ((11025, 30381, "Cerulean Hidden Tear"),)),
    ("m60_51_40_00", 1051400800, 30415, "Minor Erdtree, Dragonbarrow",
     "Defeat the Putrid Avatar at the Minor Erdtree near Dragonbarrow Cave.", 6053.409, 6201.769,
     ((11026, 30416, "Stonebarb Cracked Tear"),)),
    ("m60_38_48_00", 1038480800, 30200, "Minor Erdtree, northeastern Liurnia",
     "Defeat the Erdtree Avatar at the Minor Erdtree near Frenzied Flame Village.", 2657.832, 4326.922,
     ((11030, 30201, "Lightning-Shrouding Cracked Tear"), (11031, 30202, "Holy-Shrouding Cracked Tear"))),
)


def crystal_tear_reward_markers():
    for map_id, anchor, root_lot, place, directions, x, y, items in _SOURCES:
        yield {
            "id": f"err:crystal:lot:{root_lot}",
            "layer": "lands_between", "x": x, "y": y,
            "kind": "crystal", "kinds": ["crystal"],
            "source": "err_2_3_9_1_regulation_placement",
            "source_map_ids": [map_id], "source_anchor": anchor, "lot_id": root_lot,
            "label": items[0][2] if len(items) == 1 else place,
            "acquisition_label": place, "description": directions,
            "acquisition_source_type": "map_pickup" if isinstance(anchor, str) else "event_reward",
            "loot": [
                {"category": "item", "id": f"err:goods:{item_id}", "name": name,
                 "quantity": 1, "lot_id": lot}
                for item_id, lot, name in items
            ],
        }


# Each DLC lot is in the award group passed by the encounter event. The actor
# is in a parent map tile. These links guide players to named landmarks until
# the parent tile projection can be validated against the atlas.
TEAR_LANDMARK_ROUTES = {
    11033: (
        "Blighted Avatar, Deeproot Depths", "Defeat the Blighted Avatar in Deeproot Depths.",
        "err:boss:a6275544ffa7e133", "Deeproot Depths encounter",
    ),
    11032: (
        "Ellac River downstream", "Defeat the Furnace Golem at the downstream end of Ellac River.",
        "reference:g76830", "Ellac River Downstream Site of Grace",
    ),
    2011010: (
        "Shadow Keep main gate", "Defeat the Furnace Golem on the approach to Shadow Keep’s main gate.",
        "reference:g72102", "Shadow Keep Main Gate Site of Grace",
    ),
    2011020: (
        "Ancient Ruins of Rauh", "Defeat the Furnace Golem in the Ancient Ruins of Rauh.",
        "reference:g76942", "Rauh Ancient Ruins, West Site of Grace",
    ),
    2011030: (
        "Church District Highroad", "Defeat the Furnace Golem on Church District Highroad in Scadu Altus.",
        "reference:g76905", "Church District Highroad Site of Grace",
    ),
    2011040: (
        "Castle Watering Hole", "Defeat the active Furnace Golem near Castle Watering Hole, outside the Ruins of Unte.",
        "reference:g76916", "Castle Watering Hole Site of Grace",
    ),
    2011050: (
        "Ruins of Unte", "Wake the dormant Furnace Golem blocking the entrance with a Hefty Furnace Pot, then defeat it.",
        "reference:g76916", "Castle Watering Hole Site of Grace",
    ),
    2011060: (
        "Charo’s Hidden Grave", "Defeat the Furnace Golem in Charo’s Hidden Grave.",
        "reference:g76841", "Charo’s Hidden Grave Site of Grace",
    ),
    2011070: (
        "Scorched Ruins, Gravesite Plain", "Defeat the Furnace Golem roaming near the Scorched Ruins.",
        "reference:g76801", "Scorched Ruins Site of Grace",
    ),
}
