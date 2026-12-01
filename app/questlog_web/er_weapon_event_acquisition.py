"""ER 1.17.3 weapon awards keyed by item, map, and exact award lot."""

_ENCOUNTERS = (
    (8030000, "m60_44_35_00", 30130, "Bloodhound Knight Darriwil", "Forlorn Hound Evergaol, Limgrave"),
    (12520000, "m61_48_41_00", 2048410980, "the Black Knight at the Church of Consolation", "Gravesite Plain"),
    (15020000, "m31_18_00_00", 20410, "the Omenkiller and Miranda", "Perfumer’s Grotto"),
    (15130000, "m60_42_51_00", 1042510900, "the Valiant Gargoyle on the steps to Leyndell", "Capital Outskirts"),
    (17050000, "m60_37_49_00", 1037490301, "Festering Fingerprint Vyke", "Church of Inhibition, Liurnia"),
    (18160000, "m60_52_41_00", 30426, "Black Blade Kindred", "outside the Bestial Sanctum, Dragonbarrow"),
    (20050000, "m60_50_56_00", 1050560700, "Juno Hoslow", "near the Shack of the Lofty, Mountaintops of the Giants"),
    (21530000, "m61_52_42_00", 2052420500, "the Madding Hand", "Abyssal Woods"),
    (23020000, "m32_04_00_00", 20630, "the Stonedigger Troll", "Old Altus Tunnel"),
    (23140000, "m15_00_00_00", 15001280, "the Putrid Avatar that patrols the rampart", "Elphael, Brace of the Haligtree"),
    (32030000, "m12_02_00_00", 12020435, "the Crucible Knight overlooking Siofra Aqueduct", "Siofra Aqueduct, Nokron"),
    (32500000, "m61_47_45_00", 30955, "Black Knight Garrew", "Fog Rift Fort"),
)

BASE_WEAPON_EVENTS = {
    (item, map_id, lot): ("Encounter reward", f"Defeat {actor}", f"Defeat {actor} at {place} to claim the reward.", place)
    for item, map_id, lot, actor, place in _ENCOUNTERS
}

BASE_WEAPON_EVENTS.update({
    (2090000, "m12_03_00_00", 103410): (
        "Quest reward", "Collect the sword from D’s twin brother",
        "Give the Twinned Set to D’s brother at Siofra Aqueduct. After Fia’s quest, return to the Prince of Death’s Throne and reload the area to collect the sword where he stood.",
        "Prince of Death’s Throne, Deeproot Depths",
    ),
    (3160000, "m60_45_52_00", 113800): (
        "Invasion reward", "Defeat the Dung Eater",
        "After freeing the Dung Eater, defeat him when he invades in the outer moat below Leyndell.",
        "Leyndell outer moat",
    ),
    (3160000, "m35_00_00_00", 113820): (
        "NPC reward", "Defeat the Dung Eater in his cell",
        "Find the Dung Eater in the sewer gaol in the Subterranean Shunning-Grounds. Defeating him there also yields the sword.",
        "Subterranean Shunning-Grounds",
    ),
    (3160000, "m35_00_00_00", 103824): (
        "NPC reward", "Collect the Dung Eater’s sword",
        "Look for the sword at the Dung Eater’s gaol in the Subterranean Shunning-Grounds if his quest leaves it there.",
        "Subterranean Shunning-Grounds",
    ),
    (5030000, "m11_10_00_00", 103580): (
        "Quest reward", "Speak to Sorcerer Rogier",
        "After defeating Godrick, speak to Rogier at Roundtable Hold and tell him about the victory to receive his rapier.",
        "Roundtable Hold",
    ),
    (7510000, "m20_01_00_00", 116100): (
        "Encounter reward", "Collect Falx from Hornsent",
        "If Hornsent joins Leda’s side in Enir-Ilim, collect Falx from him after defeating Leda and her allies.",
        "Enir-Ilim",
    ),
    (8510000, "m20_01_00_00", 106010): (
        "Encounter reward", "Collect the greatsword from Redmane Freyja",
        "If Freyja joins Leda’s side in Enir-Ilim, collect her greatsword after defeating Leda and her allies.",
        "Enir-Ilim",
    ),
    (9010000, "m60_39_52_00", 101630): (
        "Quest reward", "Collect Nagakiba from Bloody Finger Hunter Yura",
        "Follow Yura’s quest to the Second Church of Marika and speak to him there. Collect Nagakiba before Eleonora’s invasion.",
        "Second Church of Marika, Altus Plateau",
    ),
    (9080000, "m16_00_00_00", 100770): (
        "Quest reward", "Report the Rileigh contract to Tanith",
        "Defeat Rileigh the Idle on the second Volcano Manor contract. Return to Tanith to receive the Serpentbone Blade.",
        "Volcano Manor",
    ),
    (11060000, "m12_05_00_00", 100360): (
        "Invasion reward", "Defeat White Mask Varré",
        "In Mohgwyn Palace, use Varré’s red summon sign near the Dynasty Mausoleum Midpoint. After the invasion, speak to him beside the sign to collect his bouquet.",
        "Dynasty Mausoleum Midpoint, Mohgwyn Palace",
    ),
    (12200000, "m13_00_00_00", 102921): (
        "Invasion reward", "Defeat Recusant Bernahl",
        "Defeat Bernahl when he invades on the path north of the Beside the Great Bridge Site of Grace.",
        "Crumbling Farum Azula",
    ),
    (13010000, "m11_05_00_00", 103701): (
        "NPC pickup", "Collect Brother Corhyn’s flail",
        "If Brother Corhyn dies in Leyndell, Ashen Capital, check where he was sitting for his equipment.",
        "Leyndell, Ashen Capital",
    ),
    (18030000, "m60_33_44_00", 100611): (
        "Invasion reward", "Defeat Edgar the Revenger",
        "Go to the Revenger’s Shack in western Liurnia and defeat Edgar when he invades for his +8 halberd.",
        "Revenger’s Shack, Liurnia",
    ),
    (18030000, "m60_43_31_00", 110621): (
        "NPC pickup", "Collect Edgar’s halberd at Castle Morne",
        "If Edgar dies at Castle Morne, collect the +8 halberd he leaves behind.",
        "Castle Morne, Weeping Peninsula",
    ),
    (19500000, "m20_01_00_00", 106224): (
        "Quest reward", "Collect Obsidian Lamina from Sir Ansbach",
        "Complete Sir Ansbach’s quest, then defeat Promised Consort Radahn. Collect the weapon beside Ansbach in the arena afterward.",
        "Enir-Ilim",
    ),
    (21500000, "m20_01_00_00", 106320): (
        "Quest reward", "Collect the needle from Thiollier",
        "Complete Thiollier’s quest, then defeat Promised Consort Radahn. Collect the weapon beside Thiollier in the arena afterward.",
        "Enir-Ilim",
    ),
    (21070000, "m60_44_52_00", 113012): (
        "NPC pickup", "Collect Iron Ball from Blackguard Big Boggart",
        "If the Dung Eater kills Boggart during his quest, loot Boggart’s body near the Leyndell outer moat.",
        "Leyndell outer moat",
    ),
    (32520000, "m20_01_00_00", 116401): (
        "Encounter reward", "Collect Moore’s shield after Leda’s fight",
        "If Moore joins Leda’s side in Enir-Ilim, collect his shield after defeating Leda and her allies.",
        "Enir-Ilim",
    ),
    (32520000, "m61_47_46_00", 106421): (
        "NPC pickup", "Collect Moore’s shield near the Church of the Crusade",
        "If you tell Moore to remain sad forever, look for his body near the Church of the Crusade.",
        "Church of the Crusade, Scadu Altus",
    ),
    (33200000, "m14_00_00_00", 103601): (
        "NPC reward", "Collect the staff from Thops",
        "Give Thops the spare Academy Glintstone Key at the Church of Irith. After he leaves, collect the staff from his body near the Schoolhouse Classroom Site of Grace.",
        "Academy of Raya Lucaria",
    ),
    (52030000, "m60_39_53_00", 1039530701): (
        "Invasion reward", "Defeat Rileigh the Idle",
        "Accept the second Volcano Manor contract and defeat Rileigh using his red invasion sign in the Altus Plateau ravine.",
        "Altus Plateau ravine",
    ),
})

for lot in (107110, 107120):
    BASE_WEAPON_EVENTS[42500000, "m61_52_40_00", lot] = (
        "NPC pickup", "Collect Igon’s greatbow",
        "After defeating Bayle the Dread, return to where you found Igon on the path to Jagged Peak and collect his gear.",
        "Foot of Jagged Peak",
    )

for item, lot in ((42030000, 18000900), (51000000, 18000901)):
    BASE_WEAPON_EVENTS[item, "m18_00_00_00", lot] = (
        "Trap reward", "Destroy the chariot in Fringefolk Hero’s Grave",
        "Drop a hanging pot onto the chariot as it passes underneath. Destroying it awards the bow and Great Arrows.",
        "Fringefolk Hero’s Grave",
    )

for map_id, places in {
    "m40_00_00_00": "Fog Rift Catacombs",
    "m61_45_47_00": "Ruins of Unte",
    "m61_45_47_10": "Ruins of Unte",
    "m61_50_46_00": "Ancient Ruins of Rauh",
}.items():
    BASE_WEAPON_EVENTS[2540000, map_id, 2045470900] = (
        "Altar pickup", f"Claim the Stone-Sheathed Sword at {places}",
        "Interact with the altar. The first of the three altars you use gives the Stone-Sheathed Sword.", places,
    )

for item, lot, form, map_ids in (
    (2550000, 2045470500, "Light", ("m61_45_47_00", "m61_45_47_10", "m61_50_46_00")),
    (2560000, 2045470700, "Darkness", ("m40_00_00_00", "m61_50_46_00")),
):
    for map_id in map_ids:
        place = {"m40_00_00_00": "Fog Rift Catacombs", "m61_45_47_00": "Ruins of Unte",
                 "m61_45_47_10": "Ruins of Unte", "m61_50_46_00": "Ancient Ruins of Rauh"}[map_id]
        BASE_WEAPON_EVENTS[item, map_id, lot] = (
            "Altar transformation", f"Transform the sword at an altar of {form}",
            f"Bring the Stone-Sheathed Sword to the altar of {form} at {place}. Which altar is available depends on where you first obtained the sword.",
            place,
        )
