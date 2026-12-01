"""Player-facing joins between ERR Curio systems and regulation items."""

CURIO_GOODS = {
    "Academy": ("Academy Curio", "Sealed Academy Curio"),
    "Dragonscale": ("Dragonscale Curio", "Sealed Dragonscale Curio"),
    "Fanatic": ("Fanatic's Curio", "Sealed Fanatic's Curio"),
    "Gate": ("Gate Curio", "Sealed Gate Curio"),
    "Knifeprint": ("Knifeprint Curio", "Sealed Knifeprint Curio"),
    "Physician": ("Physician's Curio", "Physician's Sealed Curio"),
    "Poacher": ("Poacher's Curio", "Sealed Poacher's Curio"),
    "Ranah": ("Curio of Ranah", "Sealed Curio of Ranah"),
    "Scadutear": ("Scadutear Curio", "Sealed Scadutear Curio"),
}

CURIO_ROUTE_ANCHORS = {
    "Gate": (
        "Theatre of the Divine Beast",
        "Navigation anchor after the Divine Beast Dancing Lion arena; the Curio is near the initially sealed gate.",
    ),
    "Physician": (
        "Storehouse, First Floor",
        "Navigation anchor for the Specimen Storehouse route; take the western elevator and continue to the altar in the jar room.",
    ),
    "Ranah": (
        "Cerulean Coast Cross",
        "Navigation anchor only; defeat the Cemetery Shade north of this Site of Grace for the Curio.",
    ),
}

# ERR allocates every Curio Goods row to one contiguous 1,000-ID family.
# Each family contains the base item, +1/+2 tiers, named effect variants, and
# the sealed pickup. Keep this alongside the player-facing names so every
# regulation row resolves to the same Curio system and acquisition evidence.
CURIO_GOODS_ID_FAMILIES = {
    1: "Knifeprint",
    2: "Poacher",
    3: "Physician",
    4: "Scadutear",
    5: "Fanatic",
    6: "Gate",
    7: "Ranah",
    8: "Academy",
    9: "Dragonscale",
}

CURIO_NAME_FAMILY_MARKERS = {
    "academy": "Academy",
    "dragonscale": "Dragonscale",
    "fanatic": "Fanatic",
    "gate": "Gate",
    "knifeprint": "Knifeprint",
    "physician": "Physician",
    "poacher": "Poacher",
    "ranah": "Ranah",
    "scadutear": "Scadutear",
}


def curio_goods_names(name):
    return CURIO_GOODS.get(str(name or "").strip(), ("", ""))


def curio_name_for_goods(name, goods_id=None):
    try:
        numeric_id = int(goods_id)
    except (TypeError, ValueError):
        numeric_id = 0
    if 1_301_000 <= numeric_id <= 1_309_999:
        family_bucket = (numeric_id - 1_300_000) // 1_000
        family = CURIO_GOODS_ID_FAMILIES.get(family_bucket)
        if family:
            return family

    wanted = str(name or "").strip().casefold()
    exact = next((
        curio_name for curio_name, goods_names in CURIO_GOODS.items()
        if wanted in {goods_name.casefold() for goods_name in goods_names}
    ), "")
    if exact:
        return exact
    if "curio" not in wanted:
        return ""
    return next((
        family for marker, family in CURIO_NAME_FAMILY_MARKERS.items()
        if marker in wanted
    ), "")
