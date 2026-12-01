"""Manual FC clears keyed by pinned Content Finder Condition IDs."""

from collections import defaultdict
from functools import lru_cache
import re
import unicodedata

from questlog_ffxiv_journeys.duty_catalog import DUTY_CATEGORIES
from questlog_ffxiv_journeys.labels import label
from .fc_duty_expansions import DUTY_EXPANSIONS, EXPANSION_DUTIES


LEGACY_CLEAR_CATEGORIES = [
    {
        "label": "Ultimates",
        "color": "red",
        "icon": "fa-dragon",
        "items": [
            {"key": "ucob", "label": "The Unending Coil of Bahamut", "abbr": "UCoB", "patch": "4.1"},
            {"key": "uwu", "label": "The Weapon's Refrain", "abbr": "UwU", "patch": "4.3"},
            {"key": "tea", "label": "The Epic of Alexander", "abbr": "TEA", "patch": "5.1"},
            {"key": "dsr", "label": "Dragonsong's Reprise", "abbr": "DSR", "patch": "6.1"},
            {"key": "top", "label": "The Omega Protocol", "abbr": "TOP", "patch": "6.3"},
            {"key": "fru", "label": "Futures Rewritten", "abbr": "FRU", "patch": "7.2"},
        ],
    },
    {
        "label": "Savage - Arcadion (DT)",
        "color": "violet",
        "icon": "fa-skull",
        "items": [
            {"key": "m1s", "label": "AAC Light-heavyweight M1 (Savage)", "abbr": "M1S", "patch": "7.05"},
            {"key": "m2s", "label": "AAC Light-heavyweight M2 (Savage)", "abbr": "M2S", "patch": "7.05"},
            {"key": "m3s", "label": "AAC Light-heavyweight M3 (Savage)", "abbr": "M3S", "patch": "7.05"},
            {"key": "m4s", "label": "AAC Light-heavyweight M4 (Savage)", "abbr": "M4S", "patch": "7.05"},
            {"key": "m5s", "label": "AAC Cruiserweight M5 (Savage)", "abbr": "M5S", "patch": "7.21"},
            {"key": "m6s", "label": "AAC Cruiserweight M6 (Savage)", "abbr": "M6S", "patch": "7.21"},
            {"key": "m7s", "label": "AAC Cruiserweight M7 (Savage)", "abbr": "M7S", "patch": "7.21"},
            {"key": "m8s", "label": "AAC Cruiserweight M8 (Savage)", "abbr": "M8S", "patch": "7.21"},
            {"key": "m9s", "label": "AAC Heavyweight M9 (Savage)", "abbr": "M9S", "patch": "7.41"},
            {"key": "m10s", "label": "AAC Heavyweight M10 (Savage)", "abbr": "M10S", "patch": "7.41"},
            {"key": "m11s", "label": "AAC Heavyweight M11 (Savage)", "abbr": "M11S", "patch": "7.41"},
            {"key": "m12s", "label": "AAC Heavyweight M12 (Savage)", "abbr": "M12S", "patch": "7.41"},
        ],
    },
    {
        "label": "Normal - Arcadion (DT)",
        "color": "blue",
        "icon": "fa-shield-alt",
        "items": [
            {"key": "m1n", "label": "AAC Light-heavyweight M1", "abbr": "M1N", "patch": "7.0"},
            {"key": "m2n", "label": "AAC Light-heavyweight M2", "abbr": "M2N", "patch": "7.0"},
            {"key": "m3n", "label": "AAC Light-heavyweight M3", "abbr": "M3N", "patch": "7.0"},
            {"key": "m4n", "label": "AAC Light-heavyweight M4", "abbr": "M4N", "patch": "7.0"},
            {"key": "m5n", "label": "AAC Cruiserweight M5", "abbr": "M5N", "patch": "7.2"},
            {"key": "m6n", "label": "AAC Cruiserweight M6", "abbr": "M6N", "patch": "7.2"},
            {"key": "m7n", "label": "AAC Cruiserweight M7", "abbr": "M7N", "patch": "7.2"},
            {"key": "m8n", "label": "AAC Cruiserweight M8", "abbr": "M8N", "patch": "7.2"},
            {"key": "m9n", "label": "AAC Heavyweight M9", "abbr": "M9N", "patch": "7.4"},
            {"key": "m10n", "label": "AAC Heavyweight M10", "abbr": "M10N", "patch": "7.4"},
            {"key": "m11n", "label": "AAC Heavyweight M11", "abbr": "M11N", "patch": "7.4"},
            {"key": "m12n", "label": "AAC Heavyweight M12", "abbr": "M12N", "patch": "7.4"},
        ],
    },
    {
        "label": "Savage - Pandaemonium (EW)",
        "color": "amber",
        "icon": "fa-skull",
        "items": [
            {"key": "p1s", "label": "Asphodelos: The First Circle (Savage)", "abbr": "P1S", "patch": "6.0"},
            {"key": "p2s", "label": "Asphodelos: The Second Circle (Savage)", "abbr": "P2S", "patch": "6.0"},
            {"key": "p3s", "label": "Asphodelos: The Third Circle (Savage)", "abbr": "P3S", "patch": "6.0"},
            {"key": "p4s", "label": "Asphodelos: The Fourth Circle (Savage)", "abbr": "P4S", "patch": "6.0"},
            {"key": "p5s", "label": "Abyssos: The Fifth Circle (Savage)", "abbr": "P5S", "patch": "6.2"},
            {"key": "p6s", "label": "Abyssos: The Sixth Circle (Savage)", "abbr": "P6S", "patch": "6.2"},
            {"key": "p7s", "label": "Abyssos: The Seventh Circle (Savage)", "abbr": "P7S", "patch": "6.2"},
            {"key": "p8s", "label": "Abyssos: The Eighth Circle (Savage)", "abbr": "P8S", "patch": "6.2"},
            {"key": "p9s", "label": "Anabaseios: The Ninth Circle (Savage)", "abbr": "P9S", "patch": "6.4"},
            {"key": "p10s", "label": "Anabaseios: The Tenth Circle (Savage)", "abbr": "P10S", "patch": "6.4"},
            {"key": "p11s", "label": "Anabaseios: The Eleventh Circle (Savage)", "abbr": "P11S", "patch": "6.4"},
            {"key": "p12s", "label": "Anabaseios: The Twelfth Circle (Savage)", "abbr": "P12S", "patch": "6.4"},
        ],
    },
    {
        "label": "Normal - Pandaemonium (EW)",
        "color": "blue",
        "icon": "fa-shield-alt",
        "items": [
            {"key": "p1n", "label": "Asphodelos: The First Circle", "abbr": "P1N", "patch": "6.0"},
            {"key": "p2n", "label": "Asphodelos: The Second Circle", "abbr": "P2N", "patch": "6.0"},
            {"key": "p3n", "label": "Asphodelos: The Third Circle", "abbr": "P3N", "patch": "6.0"},
            {"key": "p4n", "label": "Asphodelos: The Fourth Circle", "abbr": "P4N", "patch": "6.0"},
            {"key": "p5n", "label": "Abyssos: The Fifth Circle", "abbr": "P5N", "patch": "6.2"},
            {"key": "p6n", "label": "Abyssos: The Sixth Circle", "abbr": "P6N", "patch": "6.2"},
            {"key": "p7n", "label": "Abyssos: The Seventh Circle", "abbr": "P7N", "patch": "6.2"},
            {"key": "p8n", "label": "Abyssos: The Eighth Circle", "abbr": "P8N", "patch": "6.2"},
            {"key": "p9n", "label": "Anabaseios: The Ninth Circle", "abbr": "P9N", "patch": "6.4"},
            {"key": "p10n", "label": "Anabaseios: The Tenth Circle", "abbr": "P10N", "patch": "6.4"},
            {"key": "p11n", "label": "Anabaseios: The Eleventh Circle", "abbr": "P11N", "patch": "6.4"},
            {"key": "p12n", "label": "Anabaseios: The Twelfth Circle", "abbr": "P12N", "patch": "6.4"},
        ],
    },
    {
        "label": "Savage - Eden (ShB)",
        "color": "emerald",
        "icon": "fa-skull",
        "items": [
            {"key": "e1s", "label": "Eden's Gate: Resurrection (Savage)", "abbr": "E1S", "patch": "5.0"},
            {"key": "e2s", "label": "Eden's Gate: Descent (Savage)", "abbr": "E2S", "patch": "5.0"},
            {"key": "e3s", "label": "Eden's Gate: Inundation (Savage)", "abbr": "E3S", "patch": "5.0"},
            {"key": "e4s", "label": "Eden's Gate: Sepulture (Savage)", "abbr": "E4S", "patch": "5.0"},
            {"key": "e5s", "label": "Eden's Verse: Fulmination (Savage)", "abbr": "E5S", "patch": "5.2"},
            {"key": "e6s", "label": "Eden's Verse: Furor (Savage)", "abbr": "E6S", "patch": "5.2"},
            {"key": "e7s", "label": "Eden's Verse: Iconoclasm (Savage)", "abbr": "E7S", "patch": "5.2"},
            {"key": "e8s", "label": "Eden's Verse: Refulgence (Savage)", "abbr": "E8S", "patch": "5.2"},
            {"key": "e9s", "label": "Eden's Promise: Umbra (Savage)", "abbr": "E9S", "patch": "5.4"},
            {"key": "e10s", "label": "Eden's Promise: Litany (Savage)", "abbr": "E10S", "patch": "5.4"},
            {"key": "e11s", "label": "Eden's Promise: Anamorphosis (Savage)", "abbr": "E11S", "patch": "5.4"},
            {"key": "e12s", "label": "Eden's Promise: Eternity (Savage)", "abbr": "E12S", "patch": "5.4"},
        ],
    },
    {
        "label": "Savage - Omega (SB)",
        "color": "cyan",
        "icon": "fa-skull",
        "items": [
            {"key": "o1s", "label": "Deltascape V1.0 (Savage)", "abbr": "O1S", "patch": "4.0"},
            {"key": "o2s", "label": "Deltascape V2.0 (Savage)", "abbr": "O2S", "patch": "4.0"},
            {"key": "o3s", "label": "Deltascape V3.0 (Savage)", "abbr": "O3S", "patch": "4.0"},
            {"key": "o4s", "label": "Deltascape V4.0 (Savage)", "abbr": "O4S", "patch": "4.0"},
            {"key": "o5s", "label": "Sigmascape V1.0 (Savage)", "abbr": "O5S", "patch": "4.2"},
            {"key": "o6s", "label": "Sigmascape V2.0 (Savage)", "abbr": "O6S", "patch": "4.2"},
            {"key": "o7s", "label": "Sigmascape V3.0 (Savage)", "abbr": "O7S", "patch": "4.2"},
            {"key": "o8s", "label": "Sigmascape V4.0 (Savage)", "abbr": "O8S", "patch": "4.2"},
            {"key": "o9s", "label": "Alphascape V1.0 (Savage)", "abbr": "O9S", "patch": "4.4"},
            {"key": "o10s", "label": "Alphascape V2.0 (Savage)", "abbr": "O10S", "patch": "4.4"},
            {"key": "o11s", "label": "Alphascape V3.0 (Savage)", "abbr": "O11S", "patch": "4.4"},
            {"key": "o12s", "label": "Alphascape V4.0 (Savage)", "abbr": "O12S", "patch": "4.4"},
        ],
    },
    {
        "label": "Savage - Alexander (HW)",
        "color": "yellow",
        "icon": "fa-skull",
        "items": [
            {"key": "a1s", "label": "The Fist of the Father (Savage)", "abbr": "A1S", "patch": "3.0"},
            {"key": "a2s", "label": "The Cuff of the Father (Savage)", "abbr": "A2S", "patch": "3.0"},
            {"key": "a3s", "label": "The Arm of the Father (Savage)", "abbr": "A3S", "patch": "3.0"},
            {"key": "a4s", "label": "The Burden of the Father (Savage)", "abbr": "A4S", "patch": "3.0"},
            {"key": "a5s", "label": "The Fist of the Son (Savage)", "abbr": "A5S", "patch": "3.2"},
            {"key": "a6s", "label": "The Cuff of the Son (Savage)", "abbr": "A6S", "patch": "3.2"},
            {"key": "a7s", "label": "The Arm of the Son (Savage)", "abbr": "A7S", "patch": "3.2"},
            {"key": "a8s", "label": "The Burden of the Son (Savage)", "abbr": "A8S", "patch": "3.2"},
            {"key": "a9s", "label": "Eyes of the Creator (Savage)", "abbr": "A9S", "patch": "3.4"},
            {"key": "a10s", "label": "Breath of the Creator (Savage)", "abbr": "A10S", "patch": "3.4"},
            {"key": "a11s", "label": "Heart of the Creator (Savage)", "abbr": "A11S", "patch": "3.4"},
            {"key": "a12s", "label": "Soul of the Creator (Savage)", "abbr": "A12S", "patch": "3.4"},
        ],
    },
    {
        "label": "The Binding Coil (ARR)",
        "color": "orange",
        "icon": "fa-fire",
        "items": [
            {"key": "t1", "label": "Turn 1", "abbr": "T1", "patch": "2.0"},
            {"key": "t2", "label": "Turn 2", "abbr": "T2", "patch": "2.0"},
            {"key": "t3", "label": "Turn 3", "abbr": "T3", "patch": "2.0"},
            {"key": "t4", "label": "Turn 4", "abbr": "T4", "patch": "2.0"},
            {"key": "t5", "label": "Turn 5", "abbr": "T5", "patch": "2.0"},
            {"key": "t6", "label": "Turn 6 (2nd Coil)", "abbr": "T6", "patch": "2.2"},
            {"key": "t7", "label": "Turn 7 (2nd Coil)", "abbr": "T7", "patch": "2.2"},
            {"key": "t8", "label": "Turn 8 (2nd Coil)", "abbr": "T8", "patch": "2.2"},
            {"key": "t9", "label": "Turn 9 (2nd Coil)", "abbr": "T9", "patch": "2.2"},
            {"key": "t10", "label": "Turn 10 (Final Coil)", "abbr": "T10", "patch": "2.4"},
            {"key": "t11", "label": "Turn 11 (Final Coil)", "abbr": "T11", "patch": "2.4"},
            {"key": "t12", "label": "Turn 12 (Final Coil)", "abbr": "T12", "patch": "2.4"},
            {"key": "t13", "label": "Turn 13 (Final Coil)", "abbr": "T13", "patch": "2.4"},
        ],
    },
    {
        "label": "Alliance Raids",
        "color": "sky",
        "icon": "fa-shield-halved",
        "items": [
            {"key": "labyrinth", "label": "The Labyrinth of the Ancients", "abbr": "LotA", "patch": "2.1"},
            {"key": "syrcus", "label": "Syrcus Tower", "abbr": "ST", "patch": "2.3"},
            {"key": "world_of_darkness", "label": "The World of Darkness", "abbr": "WoD", "patch": "2.5"},
            {"key": "void_ark", "label": "The Void Ark", "abbr": "VA", "patch": "3.1"},
            {"key": "weeping_city", "label": "The Weeping City of Mhach", "abbr": "WC", "patch": "3.3"},
            {"key": "dun_scaith", "label": "Dun Scaith", "abbr": "DS", "patch": "3.5"},
            {"key": "return_ivalice", "label": "The Royal City of Rabanastre", "abbr": "RCR", "patch": "4.1"},
            {"key": "ridorana", "label": "The Ridorana Lighthouse", "abbr": "RL", "patch": "4.3"},
            {"key": "orbonne", "label": "The Orbonne Monastery", "abbr": "OM", "patch": "4.5"},
            {"key": "copied_factory", "label": "The Copied Factory", "abbr": "CF", "patch": "5.1"},
            {"key": "puppet_bunker", "label": "The Puppet's Bunker", "abbr": "PB", "patch": "5.3"},
            {"key": "tower_of_babil", "label": "The Tower at Paradigm's Breach", "abbr": "TPB", "patch": "5.5"},
            {"key": "aglaia", "label": "Aglaia", "abbr": "Ag", "patch": "6.1"},
            {"key": "euphrosyne", "label": "Euphrosyne", "abbr": "Eu", "patch": "6.3"},
            {"key": "thaleia", "label": "Thaleia", "abbr": "Th", "patch": "6.5"},
            {"key": "urqopacha", "label": "Jeuno: The First Walk", "abbr": "J1", "patch": "7.1"},
            {"key": "kozamauka", "label": "Echoes of Vana'diel", "abbr": "EoV", "patch": "7.3"},
            {"key": "yak_tel", "label": "Cenote Ja Ja Gural", "abbr": "CJG", "patch": "7.5"},
        ],
    },
    {
        "label": "Extreme Trials",
        "color": "pink",
        "icon": "fa-bolt",
        "items": [
            {"key": "ifrit_ex", "label": "The Navel (Extreme)", "abbr": "Ifrit EX", "patch": "2.0"},
            {"key": "titan_ex", "label": "The Navel (Extreme)", "abbr": "Titan EX", "patch": "2.0"},
            {"key": "garuda_ex", "label": "The Howling Eye (Extreme)", "abbr": "Garuda EX", "patch": "2.0"},
            {"key": "ultima_ex", "label": "The Minstrel's Ballad: Ultima's Bane", "abbr": "Ultima EX", "patch": "2.1"},
            {"key": "thornmarch_ex", "label": "Thornmarch (Extreme)", "abbr": "Good King EX", "patch": "2.2"},
            {"key": "leviathan_ex", "label": "The Whorleater (Extreme)", "abbr": "Leviathan EX", "patch": "2.2"},
            {"key": "ramuh_ex", "label": "The Striking Tree (Extreme)", "abbr": "Ramuh EX", "patch": "2.3"},
            {"key": "shiva_ex", "label": "Akh Afah Amphitheatre (Extreme)", "abbr": "Shiva EX", "patch": "2.4"},
            {"key": "ravana_ex", "label": "Thok ast Thok (Extreme)", "abbr": "Ravana EX", "patch": "3.0"},
            {"key": "bismarck_ex", "label": "The Limitless Blue (Extreme)", "abbr": "Bismarck EX", "patch": "3.0"},
            {"key": "thordan_ex", "label": "The Minstrel's Ballad: Thordan's Reign", "abbr": "Thordan EX", "patch": "3.1"},
            {"key": "sephirot_ex", "label": "Containment Bay S1T7 (Extreme)", "abbr": "Sephirot EX", "patch": "3.2"},
            {"key": "nidhogg_ex", "label": "The Minstrel's Ballad: Nidhogg's Rage", "abbr": "Nidhogg EX", "patch": "3.3"},
            {"key": "sophia_ex", "label": "Containment Bay P1T6 (Extreme)", "abbr": "Sophia EX", "patch": "3.4"},
            {"key": "zurvan_ex", "label": "Containment Bay Z1T9 (Extreme)", "abbr": "Zurvan EX", "patch": "3.5"},
            {"key": "susano_ex", "label": "The Pool of Tribute (Extreme)", "abbr": "Susano EX", "patch": "4.0"},
            {"key": "lakshmi_ex", "label": "Emanation (Extreme)", "abbr": "Lakshmi EX", "patch": "4.0"},
            {"key": "shinryu_ex", "label": "The Minstrel's Ballad: Shinryu's Domain", "abbr": "Shinryu EX", "patch": "4.1"},
            {"key": "byakko_ex", "label": "The Jade Stoa (Extreme)", "abbr": "Byakko EX", "patch": "4.2"},
            {"key": "tsukuyomi_ex", "label": "The Minstrel's Ballad: Tsukuyomi's Pain", "abbr": "Tsukuyomi EX", "patch": "4.3"},
            {"key": "suzaku_ex", "label": "Hells' Kier (Extreme)", "abbr": "Suzaku EX", "patch": "4.4"},
            {"key": "seiryu_ex", "label": "The Wreath of Snakes (Extreme)", "abbr": "Seiryu EX", "patch": "4.5"},
            {"key": "hades_ex", "label": "The Minstrel's Ballad: Hades's Elegy", "abbr": "Hades EX", "patch": "5.0"},
            {"key": "titania_ex", "label": "The Dancing Plague (Extreme)", "abbr": "Titania EX", "patch": "5.0"},
            {"key": "innocence_ex", "label": "The Crown of the Immaculate (Extreme)", "abbr": "Innocence EX", "patch": "5.1"},
            {"key": "ruby_weapon_ex", "label": "Cinder Drift (Extreme)", "abbr": "Ruby EX", "patch": "5.2"},
            {"key": "diamond_weapon_ex", "label": "Castrum Marinum (Extreme)", "abbr": "Diamond EX", "patch": "5.4"},
            {"key": "emerald_weapon_ex", "label": "The Cloud Deck (Extreme)", "abbr": "Emerald EX", "patch": "5.4"},
            {"key": "eden_ex", "label": "The Minstrel's Ballad: Memoria Misera", "abbr": "Eden EX", "patch": "5.5"},
            {"key": "hydaelyn_ex", "label": "The Mothercrystal (Extreme)", "abbr": "Hydaelyn EX", "patch": "6.0"},
            {"key": "zodiark_ex", "label": "The Dark Inside (Extreme)", "abbr": "Zodiark EX", "patch": "6.0"},
            {"key": "endsinger_ex", "label": "The Minstrel's Ballad: Endsinger's Aria", "abbr": "Endsinger EX", "patch": "6.1"},
            {"key": "barbariccia_ex", "label": "Mount Ordeals (Extreme)", "abbr": "Barbariccia EX", "patch": "6.2"},
            {"key": "rubicante_ex", "label": "The Voidcast Dais (Extreme)", "abbr": "Rubicante EX", "patch": "6.3"},
            {"key": "golbez_ex", "label": "The Gilded Araya (Extreme)", "abbr": "Golbez EX", "patch": "6.4"},
            {"key": "zeromus_ex", "label": "The Minstrel's Ballad: Zeromus's Omen", "abbr": "Zeromus EX", "patch": "6.4"},
            {"key": "valigarmanda_ex", "label": "Recollection (Extreme)", "abbr": "Valigarmanda EX", "patch": "7.0"},
            {"key": "sphene_ex", "label": "The Minstrel's Ballad: Sphene's Burden", "abbr": "Sphene EX", "patch": "7.0"},
            {"key": "zoraal_ja_ex", "label": "Everkeep (Extreme)", "abbr": "Zoraal Ja EX", "patch": "7.1"},
            {"key": "futures_rewritten_ex", "label": "The Futures Rewritten (Extreme)", "abbr": "FRU EX", "patch": "7.2"},
            {"key": "enuo_ex", "label": "The Minstrel's Ballad: Enuo's Snare", "abbr": "Enuo EX", "patch": "7.5"},
        ],
    },
    {
        "label": "Variant / Criterion",
        "color": "teal",
        "icon": "fa-dungeon",
        "items": [
            {"key": "sil_var", "label": "Another Sildihn Subterrane", "abbr": "ASS Var", "patch": "6.25"},
            {"key": "sil_crit", "label": "Another Sildihn Subterrane (Criterion)", "abbr": "ASS Crit", "patch": "6.25"},
            {"key": "sil_crit_s", "label": "Another Sildihn Subterrane (Savage)", "abbr": "ASS Crit (S)", "patch": "6.25"},
            {"key": "mts_var", "label": "Another Mount Rokkon", "abbr": "AMR Var", "patch": "6.45"},
            {"key": "mts_crit", "label": "Another Mount Rokkon (Criterion)", "abbr": "AMR Crit", "patch": "6.45"},
            {"key": "mts_crit_s", "label": "Another Mount Rokkon (Savage)", "abbr": "AMR Crit (S)", "patch": "6.45"},
            {"key": "aai_var", "label": "Another Aloalo Island", "abbr": "AAI Var", "patch": "6.51"},
            {"key": "aai_crit", "label": "Another Aloalo Island (Criterion)", "abbr": "AAI Crit", "patch": "6.51"},
            {"key": "aai_crit_s", "label": "Another Aloalo Island (Savage)", "abbr": "AAI Crit (S)", "patch": "6.51"},
            {"key": "ort_var", "label": "Another Tender Valley", "abbr": "ATV Var", "patch": "7.1"},
            {"key": "ort_crit", "label": "Another Tender Valley (Criterion)", "abbr": "ATV Crit", "patch": "7.1"},
            {"key": "ort_crit_s", "label": "Another Tender Valley (Savage)", "abbr": "ATV Crit (S)", "patch": "7.1"},
        ],
    },
]

UNVERIFIED_EXPANSION = 'Expansion unverified'
CLEAR_EXPANSIONS = (*EXPANSION_DUTIES, UNVERIFIED_EXPANSION)
# The territory rows identify map expansions but do not identify playable events.
_UNIDENTIFIED_EVENT_IDS = {70, 71}

# These historical display names differ from the pinned sheet. Map only when
# the old key and label identify the same duty. Conflicting old rows stay visible.
_REVIEWED_IDS = {
    'ucob': 280, 'uwu': 539, 'tea': 694, 'dsr': 788, 'top': 908, 'fru': 1006,
    'hydaelyn_ex': 791, 'zodiark_ex': 803,
    'm5n': 1019, 'm5s': 1020, 'm6n': 1021, 'm6s': 1022,
    'm7n': 1023, 'm7s': 1024, 'm8n': 1025, 'm8s': 1026,
    'm9n': 1068, 'm9s': 1069, 'm10n': 1070, 'm10s': 1071,
    'm11n': 1072, 'm11s': 1073, 'm12n': 1074, 'm12s': 1075,
    'a1s': 116, 'a2s': 117, 'a3s': 118, 'a4s': 119,
    'a5s': 147, 'a6s': 148, 'a7s': 149, 'a8s': 150,
    'a9s': 190, 'a10s': 191, 'a11s': 192, 'a12s': 193,
    't1': 93, 't2': 94, 't3': 95, 't4': 96, 't5': 97,
    't6': 98, 't7': 99, 't8': 100, 't9': 101,
    't10': 107, 't11': 108, 't12': 109, 't13': 110,
}
_AMBIGUOUS_KEYS = {
    'ifrit_ex', 'eden_ex', 'rubicante_ex', 'golbez_ex', 'zeromus_ex',
    'valigarmanda_ex', 'futures_rewritten_ex', 'enuo_ex', 'kozamauka', 'yak_tel',
}

_GROUPS = (
    ('Dungeons', 'blue', 'fa-dungeon'),
    ('Alliance raids', 'sky', 'fa-shield-halved'),
    ('Raids and Coils', 'blue', 'fa-shield-alt'),
    ('Savage raids', 'violet', 'fa-skull'),
    ('Ultimate raids', 'red', 'fa-dragon'),
    ('Trials', 'blue', 'fa-bolt'),
    ('Extreme trials and Minstrel’s Ballads', 'pink', 'fa-bolt'),
)


def _name_key(name):
    normalized = unicodedata.normalize('NFKC', name).casefold().removeprefix('the ')
    return re.sub(r'[^\w]+', '', normalized)


def _group(category, name):
    if category == 'Raids':
        if '(Ultimate)' in name:
            return 'Ultimate raids'
        if '(Savage)' in name:
            return 'Savage raids'
        return 'Raids and Coils'
    if category == 'Trials' and ('(Extreme)' in name or "Minstrel's Ballad:" in name):
        return 'Extreme trials and Minstrel’s Ballads'
    return category


@lru_cache(maxsize=1)
def clear_catalog():
    names_by_group = defaultdict(list)
    items_by_id = {}
    grouped = defaultdict(list)
    for category, ids in DUTY_CATEGORIES.items():
        for duty_id in ids:
            name = label('ContentFinderCondition', duty_id)
            if not name:
                continue
            expansion = (
                UNVERIFIED_EXPANSION if duty_id in _UNIDENTIFIED_EVENT_IDS
                else DUTY_EXPANSIONS.get(duty_id, UNVERIFIED_EXPANSION)
            )
            item = {'key': f'duty_{duty_id}', 'label': name[0].upper() + name[1:], 'expansion': expansion}
            items_by_id[duty_id] = item
            names_by_group[category, _name_key(name)].append(duty_id)
            grouped[_group(category, name)].append(item)

    if not items_by_id:
        return LEGACY_CLEAR_CATEGORIES, {}, {}

    canonical = {}
    alternate_keys = defaultdict(list)
    remaining = []
    for old_group in LEGACY_CLEAR_CATEGORIES:
        group_name = old_group['label']
        source_category = {
            'Alliance Raids': 'Alliance raids', 'Extreme Trials': 'Trials',
        }.get(group_name, 'Raids')
        leftover = []
        for item in old_group['items']:
            key = item['key']
            if group_name == 'Variant / Criterion' or key in _AMBIGUOUS_KEYS:
                leftover.append(item)
                continue
            matches = names_by_group[source_category, _name_key(item['label'])]
            duty_id = _REVIEWED_IDS.get(key) or (matches[0] if len(matches) == 1 else None)
            current = items_by_id.get(duty_id)
            if not current:
                leftover.append(item)
                continue
            canonical[key] = current['key']
            alternate_keys[current['key']].append(key)
            current.setdefault('abbr', item['abbr'])
        if leftover:
            title = group_name if group_name == 'Variant / Criterion' else f'{group_name} (legacy)'
            remaining.append({**old_group, 'label': title, 'items': leftover})

    categories = [
        {'label': name, 'color': color, 'icon': icon, 'items': grouped[name]}
        for name, color, icon in _GROUPS if grouped[name]
    ]
    return categories + remaining, canonical, alternate_keys


@lru_cache(maxsize=1)
def clear_names():
    categories, aliases, _ = clear_catalog()
    names = {item['key']: item['label'] for group in categories for item in group['items']}
    return {**names, **{key: names[canonical] for key, canonical in aliases.items()}}


def canonical_clear_key(content_key):
    return clear_catalog()[1].get(content_key, content_key)


def matching_clear_keys(content_key):
    canonical = canonical_clear_key(content_key)
    return canonical, (canonical, *clear_catalog()[2].get(canonical, ()))
